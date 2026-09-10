"""회원↔캐릭터 관계 단계(ADR-0015).

단계는 (member, character) 쌍마다 다르다. 통화 한 판이 미션 하나이고, 깨면 한 단계
오른다. 3단계가 상한이고 그게 여자친구다.

진행은 되돌아가지 않는다. 올릴 때는 언제나 `max()` 를 쓴다 — 통화 종료가 재시도되거나
중복 호출돼도 두 단계 오르지 않게 하려는 것이다.

단계 이름(`알아가는 중`·`썸타는 중`·`여자친구`)은 여기서 다루지 않는다. 제품 카피는
자주 바뀌므로 서버는 번호만 소유하고, 문자열은 클라이언트가 번호로 고른다.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member_stage_settlement import MemberStageSettlement
from app.models.member.member_character import MemberCharacter

#: 마지막 단계. 여기 도달하면 여자친구다.
GIRLFRIEND_STAGE = 3
#: 아직 첫 미션도 깨지 않은 상태.
NOT_STARTED = 0

#: 호감도 축. chat-svc 가 쓰는 이름 그대로다.
AXES = ("familiarity", "trust", "comfort", "attraction")

logger = logging.getLogger(__name__)


async def get_stage(db: AsyncSession, *, member_id: int | None, character_id: int) -> int:
    """이 회원이 이 캐릭터와 어디까지 왔는지. 행이 없거나 비로그인이면 0.

    **이 값이 정본이다**(ADR-0017). 예전에는 chat-svc journey 의 PASSED 개수를 세어 받아
    적는 미러였는데, 관계 진행의 소유권이 이쪽으로 오면서 저쪽에 묻지 않는다. 값은
    `apply_settlement` 가 정산을 반영할 때만 오른다.
    """
    if member_id is None:
        return NOT_STARTED

    local = await db.scalar(
        select(MemberCharacter.cleared_stage_count).where(
            MemberCharacter.member_id == member_id,
            MemberCharacter.character_id == character_id,
        )
    )
    return local or NOT_STARTED


async def get_stages(
    db: AsyncSession, *, member_id: int | None, character_ids: list[int]
) -> dict[int, int]:
    """character_id -> stage. 목록 화면이 캐릭터마다 조회하지 않게 한 번에 모은다."""
    if member_id is None or not character_ids:
        return {}
    rows = await db.execute(
        select(MemberCharacter.character_id, MemberCharacter.cleared_stage_count).where(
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
    if target <= (row.cleared_stage_count or NOT_STARTED):
        return row.cleared_stage_count or NOT_STARTED

    row.cleared_stage_count = target
    row.progress_updated_at = datetime.now(timezone.utc)
    await db.flush()
    return row.cleared_stage_count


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



async def apply_settlement(
    db: AsyncSession,
    *,
    member_id: int,
    character_id: int,
    run_id: str,
    stage_uid: uuid.UUID,
    passed: bool,
    axes: dict[str, int] | None,
    affinity_base: dict[str, int] | None = None,
) -> bool:
    """chat-svc 가 낸 정산 하나를 반영한다. 이미 반영했으면 아무것도 하지 않는다.

    **멱등성이 이 함수의 존재 이유다**(ADR-0017). 호감도 누적은 절대값이 아니라 델타를
    더하므로 같은 정산이 두 번 도착하면 두 번 오른다. 지금까지 중복이 막힌 유일한 이유는
    `affinity_base` 가 지워진다는 부수효과였지 이벤트를 dedupe 해서가 아니었다 — 정산을
    당기는 경로가 둘(`end_call` 의 동기 호출, 턴 종료 뒤 `schedule_finalize`)이라 같은 run
    을 두 번 반영할 창이 실재한다.

    `run_id` UNIQUE 가 그 문을 닫는다. 새 정산이면 그 자리에서 호감도를 누적하고 단계를
    올린다. 단계는 `max()` 라 원래 멱등하지만 같은 트랜잭션에 묶어 둔다.

    반환값은 "이번에 반영했는가"다. 재시도로 들어온 것과 처음 들어온 것을 호출부가
    구분해야 하는 자리가 있어서 True/False 로 나눈다.
    """
    pair = await db.scalar(
        select(MemberCharacter)
        .where(
            MemberCharacter.member_id == member_id,
            MemberCharacter.character_id == character_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    existing = await db.scalar(
        select(MemberStageSettlement).where(MemberStageSettlement.run_id == run_id)
    )
    if existing is not None:
        if (existing.member_id, existing.character_id, existing.stage_uid) != (
            member_id,
            character_id,
            stage_uid,
        ):
            raise ValueError("SETTLEMENT_IDENTITY_CONFLICT")
        return False
    ledger = MemberStageSettlement(
        member_id=member_id,
        character_id=character_id,
        stage_uid=stage_uid,
        run_id=run_id,
        outcome="PASS" if passed else "FAIL",
        axes=dict(axes) if axes else None,
    )
    db.add(ledger)
    await db.flush()
    if axes is not None and affinity_base is not None and pair is not None:
        for axis in AXES:
            delta = int(axes.get(axis, 0)) - int(affinity_base.get(axis, 0))
            setattr(pair, f"affinity_{axis}", getattr(pair, f"affinity_{axis}") + delta)
        pair.affinity_updated_at = datetime.now(timezone.utc)
        await db.flush()
    if passed:
        # 단계는 **깬 챕터의 번호**다 — 정산 건수가 아니다. 재도전이 열려 있으므로
        # (ADR-0017 §3) 같은 챕터를 두 번 깨도 단계가 두 번 오르면 안 된다.
        from app.services.character import stage_catalog

        index = await stage_catalog.gated_index(db, character_id, stage_uid)
        if index is None:
            # 우리 카탈로그에 없는 챕터를 저쪽이 정산했다. 원장에는 남기되 단계는 안 올린다 —
            # 사본이 낡았다는 신호이므로 조용히 넘기지 않는다.
            logger.warning(
                "settlement.unknown_chapter member=%s character=%s chapter=%s run=%s",
                member_id,
                character_id,
                stage_uid,
                run_id,
            )
        else:
            await advance_stage(
                db,
                member_id=member_id,
                character_id=character_id,
                to_stage=index + 1,
            )
    return True


async def last_passed_run_id(
    db: AsyncSession, *, member_id: int, character_id: int, stage_uid: uuid.UUID
) -> str | None:
    """그 챕터를 깬 **가장 최근** run 의 id. 없으면 None.

    chat-svc 가 playthrough 를 은퇴하면 "어느 run 에서 이어받나"를 스스로 계산할 수 없다.
    그 값을 우리가 `carryoverFromRunId` 로 실어 보내는데, 출처가 이 원장이다(ADR-0017).

    **가장 최근**인 것이 회차를 대신한다 — 다시 하기로 1장을 또 깨면 더 큰 id 의 행이 생기고
    2장의 조상은 자동으로 새 회차 것이 된다. 그래서 원장에 회차 축이 필요 없다.
    """
    return await db.scalar(
        select(MemberStageSettlement.run_id)
        .where(
            MemberStageSettlement.member_id == member_id,
            MemberStageSettlement.character_id == character_id,
            MemberStageSettlement.stage_uid == stage_uid,
            MemberStageSettlement.outcome == "PASS",
        )
        .order_by(MemberStageSettlement.id.desc())
        .limit(1)
    )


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
