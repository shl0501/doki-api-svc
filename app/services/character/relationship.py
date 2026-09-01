"""회원↔캐릭터 관계 단계(ADR-0015).

단계는 (member, character) 쌍마다 다르다. 통화 한 판이 미션 하나이고, 깨면 한 단계
오른다. 3단계가 상한이고 그게 여자친구다.

진행은 되돌아가지 않는다. 올릴 때는 언제나 `max()` 를 쓴다 — 통화 종료가 재시도되거나
중복 호출돼도 두 단계 오르지 않게 하려는 것이다.

단계 이름(`알아가는 중`·`썸타는 중`·`여자친구`)은 여기서 다루지 않는다. 제품 카피는
자주 바뀌므로 서버는 번호만 소유하고, 문자열은 클라이언트가 번호로 고른다.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.character.character import Character
from app.models.member.member_character import MemberCharacter
from app.services.character import chat_svc
from app.services.character.availability import is_chat_ready

#: 마지막 단계. 여기 도달하면 여자친구다.
GIRLFRIEND_STAGE = 3
#: 아직 첫 미션도 깨지 않은 상태.
NOT_STARTED = 0

#: 호감도 축. chat-svc 가 쓰는 이름 그대로다.
AXES = ("familiarity", "trust", "comfort", "attraction")


async def get_stage(db: AsyncSession, *, member_id: int | None, character_id: int) -> int:
    """이 회원이 이 캐릭터와 어디까지 왔는지. 행이 없거나 비로그인이면 0.

    위임 대상 캐릭터는 chat-svc 가 정본이다. 받아 오면 로컬에도 적어 둔다 — 화면마다
    chat-svc 를 부를 수는 없어서 이 값이 캐시 역할을 한다.

    chat-svc 가 답하지 않으면 **로컬 값을 그대로 쓴다.** 통신 한 번 실패를 '진전 없음'으로
    읽으면 멀쩡한 진행이 화면에서 사라진다.
    """
    if member_id is None:
        return NOT_STARTED

    local = await db.scalar(
        select(MemberCharacter.stage).where(
            MemberCharacter.member_id == member_id,
            MemberCharacter.character_id == character_id,
        )
    )
    local = local or NOT_STARTED

    character = await db.scalar(
        select(Character)
        .options(selectinload(Character.chapters))
        .where(Character.id == character_id)
    )
    remote = (
        await chat_svc.journey_stage(member_id, character.character_uid)
        if character is not None and is_chat_ready(character.chapters)
        else None
    )
    if remote is None or remote <= local:
        # 저쪽이 더 낮아도 내리지 않는다.
        #
        # 이 모듈의 원칙이 "진행은 되돌아가지 않는다" 인데 미러링만 그걸 어기고
        # 있었다. chat-svc 의 run 이 새로 열리거나 콘텐츠가 갈리면 깬 챕터 수가
        # 일시적으로 줄어 보이는데, 그때마다 이미 올라간 단계가 깎였다.
        return local

    await _mirror_stage(db, member_id=member_id, character_id=character_id, stage=remote)
    return remote


async def _mirror_stage(
    db: AsyncSession, *, member_id: int, character_id: int, stage: int
) -> None:
    row = await db.scalar(
        select(MemberCharacter).where(
            MemberCharacter.member_id == member_id,
            MemberCharacter.character_id == character_id,
        )
    )
    if row is None:
        return
    row.stage = stage
    row.stage_updated_at = datetime.now(timezone.utc)
    await db.flush()


async def get_stages(
    db: AsyncSession, *, member_id: int | None, character_ids: list[int]
) -> dict[int, int]:
    """character_id -> stage. 목록 화면이 캐릭터마다 조회하지 않게 한 번에 모은다."""
    if member_id is None or not character_ids:
        return {}
    rows = await db.execute(
        select(MemberCharacter.character_id, MemberCharacter.stage).where(
            MemberCharacter.member_id == member_id,
            MemberCharacter.character_id.in_(set(character_ids)),
        )
    )
    return {cid: (stage or NOT_STARTED) for cid, stage in rows.all()}


async def advance_stage(
    db: AsyncSession, *, member_id: int, character_id: int, to_stage: int
) -> int:
    """단계를 `to_stage` 까지 올린다. 이미 그 이상이면 그대로 둔다. 최종 단계를 반환한다.

    행이 없으면 만들지 않는다 — 통화를 시작했다면 `start_call` 이 이미 만들어 뒀다.
    """
    row = await db.scalar(
        select(MemberCharacter).where(
            MemberCharacter.member_id == member_id,
            MemberCharacter.character_id == character_id,
        )
    )
    if row is None:
        return NOT_STARTED

    target = min(max(to_stage, NOT_STARTED), GIRLFRIEND_STAGE)
    if target <= (row.stage or NOT_STARTED):
        return row.stage or NOT_STARTED

    row.stage = target
    row.stage_updated_at = datetime.now(timezone.utc)
    await db.flush()
    return row.stage


def band_for_stage(stage: int) -> str:
    """말투 밴드. 페르소나의 `relationship_policy` 키와 같은 값이어야 한다.

    게이트가 서면 채팅에는 3단계만 들어오지만, 게이트를 낮추거나 미리보기를 열 때
    말투가 저절로 따라오도록 매핑을 남겨 둔다.
    """
    if stage >= GIRLFRIEND_STAGE:
        return "intimate"
    if stage == 2:
        return "established"
    return "early"


# ─────────────────────────── 누적 호감도 ───────────────────────────
#
# chat-svc 의 4축은 판 하나 안에서만 산다. 새 판은 늘 기준값에서 다시 시작하므로
# 그대로 미러하면 통화할 때마다 0 으로 돌아간다. 그래서 판이 끝날 때
# **그 판의 성과(끝값 − 시작값)** 만 여기에 더한다.
#
# 판정은 chat-svc 가 한다. 이쪽은 그 결과를 누적해 들고 있을 뿐이다.


async def start_run(
    db: AsyncSession, *, member_id: int, character_id: int, axes: dict[str, int]
) -> None:
    """판이 열렸다. 시작 4축을 적어 둔다.

    기준값을 코드에 박지 않는 이유는 챕터마다 다를 수 있어서다(`entryStage`).
    """
    row = await _pair(db, member_id, character_id)
    if row is None:
        return
    row.affinity_base = {a: int(axes.get(a, 0)) for a in AXES}
    await db.flush()


async def settle_run(
    db: AsyncSession, *, member_id: int, character_id: int, axes: dict[str, int]
) -> dict[str, int] | None:
    """판이 끝났다. 시작값과의 차이를 누적하고 결과를 돌려준다.

    시작값을 모르면 아무것도 하지 않는다 — 기준을 모른 채 절대값을 더하면
    한 판 만에 호감도가 통째로 뛴다.
    """
    row = await _pair(db, member_id, character_id)
    if row is None or not row.affinity_base:
        return None

    base = row.affinity_base
    for axis in AXES:
        delta = int(axes.get(axis, 0)) - int(base.get(axis, 0))
        setattr(row, f"affinity_{axis}", getattr(row, f"affinity_{axis}") + delta)
    row.affinity_base = None
    row.affinity_updated_at = datetime.now(timezone.utc)
    await db.flush()
    return {a: getattr(row, f"affinity_{a}") for a in AXES}


async def get_affinity(
    db: AsyncSession, *, member_id: int | None, character_id: int
) -> dict[str, int]:
    if member_id is None:
        return {a: 0 for a in AXES}
    row = await _pair(db, member_id, character_id)
    if row is None:
        return {a: 0 for a in AXES}
    return {a: getattr(row, f"affinity_{a}") for a in AXES}


async def _pair(db: AsyncSession, member_id: int, character_id: int) -> MemberCharacter | None:
    return await db.scalar(
        select(MemberCharacter).where(
            MemberCharacter.member_id == member_id,
            MemberCharacter.character_id == character_id,
        )
    )
