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


async def get_affinity_gauge(
    db: AsyncSession, *, member_id: int | None, character_id: int
) -> dict[str, int]:
    """앱이 게이지로 그리는 값. 지나온 챕터 목표 합(offset) + 이번 챕터 점수(score) 다.

    비로그인이거나 행이 없으면 빈 사전이다. 키를 하나만 두는 이유는 앱이 그릴 게이지가
    하나뿐이기 때문이다 — 챕터별 내역은 affinity_stage_targets 가 이미 들고 있다.
    """
    if member_id is None:
        return {}

    row = (
        await db.execute(
            select(MemberCharacter.affinity_offset, MemberCharacter.affinity_score).where(
                MemberCharacter.member_id == member_id,
                MemberCharacter.character_id == character_id,
            )
        )
    ).one_or_none()
    if row is None:
        return {}
    offset, score = row
    return {"total": (offset or 0) + (score or 0)}


async def advance_stage(
    db: AsyncSession, *, member_id: int, character_id: int, to_stage: int
) -> int:
    """단계를 `to_stage` 까지 올린다. 이미 그 이상이면 그대로 둔다. 최종 단계를 반환한다.

    행이 없으면 만들지 않는다 — 통화를 시작했다면 `start_call` 이 이미 만들어 뒀다.

    읽고-고쳐-쓰기이므로 세션에 남은 예전 인스턴스를 그대로 믿으면 낮은 값을 덮어쓸 수
    있다. `populate_existing` 으로 이 조회가 언제나 DB 의 현재 값을 싣게 한다.
    """
    row = await db.scalar(
        select(MemberCharacter).where(
            MemberCharacter.member_id == member_id,
            MemberCharacter.character_id == character_id,
        ).execution_options(populate_existing=True)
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


# ─────────────────────────── 정산 반영 ───────────────────────────
#
# 판정은 chat-svc 가 한다. 이쪽은 그 결과를 원장에 남기고 단계를 올릴 뿐이다.
#
# chat-svc 가 판정한 값은 그 판 하나의 결과다. 우리는 그것을 **절대 점수**로만 받는다 —
# 증감(±n)을 주고받으면 키 기록과 적용 사이의 크래시 창에서 이중 계상이 생긴다.
# 4축(`affinity_{axis}`)은 080 에서 은퇴했고 `member_stage_settlement.axes` 는 이력으로만 남는다.


async def apply_settlement(
    db: AsyncSession,
    *,
    member_id: int,
    character_id: int,
    run_id: str,
    stage_uid: uuid.UUID,
    passed: bool,
    affinity_score: int | None = None,
    affinity_target: int | None = None,
) -> bool:
    """chat-svc 가 낸 정산 하나를 반영한다. 이미 반영했으면 아무것도 하지 않는다.

    **멱등성이 이 함수의 존재 이유다**(ADR-0017). 정산을 당기는 경로가 둘(`end_call` 의
    동기 호출, 턴 종료 뒤 `schedule_finalize`)이라 같은 run 이 두 번 도착할 창이 실재한다.
    한 판이 원장에 두 줄로 남으면 그 챕터를 어느 run 이 깼는지(`last_passed_run_id`)가
    흔들리고, 정산 건수를 세는 쪽에서도 같은 판이 두 번 잡힌다.

    `member_stage_settlement.run_id` UNIQUE 가 그 문을 닫는다. 이미 있는 run 이면 신원만
    맞춰 보고 아무것도 하지 않는다. 단계 상승은 `advance_stage` 의 `max()` 라 그 자체로도
    멱등하지만, 원장 기록과 같은 트랜잭션에 묶어 둘이 갈라지지 않게 한다.

    반환값은 "이번에 반영했는가"다. 재시도로 들어온 것과 처음 들어온 것을 호출부가
    구분해야 하는 자리가 있어서 True/False 로 나눈다.
    """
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
        # 4축은 080 에서 은퇴했다. 컬럼은 과거 정산 기록이라 남기고 새 행에는 쓰지 않는다.
        axes=None,
    )
    db.add(ledger)
    await db.flush()
    if passed:
        await _record_affinity(
            db,
            member_id=member_id,
            character_id=character_id,
            stage_uid=stage_uid,
            run_id=run_id,
            affinity_score=affinity_score,
            affinity_target=affinity_target,
        )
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


async def _record_affinity(
    db: AsyncSession,
    *,
    member_id: int,
    character_id: int,
    stage_uid: uuid.UUID,
    run_id: str,
    affinity_score: int | None,
    affinity_target: int | None,
) -> None:
    """PASS 정산의 챕터 점수와 목표를 `member_character` 원장에 옮긴다.

    `affinity_score` 는 **절대값으로 덮어쓴다** — 이번 챕터에서 모은 점수다. `affinity_offset`
    에는 통과한 챕터의 목표를 **더한다**. 더하기인데도 멱등한 이유는 같은 정산이 두 번
    들어오면 `apply_settlement` 첫머리의 `run_id` UNIQUE 검사가 두 번째를 돌려보내기 때문이다.

    읽고-고쳐-쓰기이므로 `advance_stage` 와 같은 이유로 `populate_existing` 을 쓴다 — 세션에
    남은 옛 인스턴스를 그대로 믿으면 그 사이 올라간 offset 을 낮은 값으로 덮어쓴다.

    점수도 목표도 없으면(옛 계약의 정산) 아무것도 하지 않는다. 원장의 `affinity_score` 는
    NOT NULL 이므로 없는 값을 0 으로 눌러 담지 않는다.

    `run_id` 는 **점수의 신원**이다. 이 값을 남겨야 "이 점수가 어느 run 것인가"가 원장에
    남고, 다음 run 의 첫 칩이 `affinity_run_id != run_id` 로 걸려 점수를 0 에서 다시 센다.
    `affinity_last_turn` 은 여기서 건드리지 않는다 — 그 값은 턴 칩이 남기는 것이고,
    정산만 지나간 run 은 `None` 인 채로 남는다(칩 쪽 가드가 `is not None` 으로 받는다).
    """
    if affinity_score is None and affinity_target is None:
        return
    row = await db.scalar(
        select(MemberCharacter)
        .where(
            MemberCharacter.member_id == member_id,
            MemberCharacter.character_id == character_id,
        )
        .execution_options(populate_existing=True)
    )
    if row is None:
        return
    if affinity_score is not None:
        row.affinity_score = affinity_score
        row.affinity_run_id = run_id
    if affinity_target is not None:
        row.affinity_offset = (row.affinity_offset or 0) + affinity_target
        targets = dict(row.affinity_stage_targets or {})
        targets[str(stage_uid)] = affinity_target
        row.affinity_stage_targets = targets
    await db.flush()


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
