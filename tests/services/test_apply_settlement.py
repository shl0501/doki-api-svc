"""정산 반영은 멱등하다(ADR-0017).

**이 파일이 `member_stage_settlement` 원장의 존재 이유다.** 정산을 당기는 경로가 둘
(`end_call` 의 동기 호출, 턴 종료 뒤 `schedule_finalize`)이라 같은 run 이 두 번 도착할
창이 실재한다. 한 판은 원장에 한 줄이어야 하고, 그 문을 `run_id` UNIQUE 가 닫는다.

4축은 080 에서 은퇴했다. 정산이 원장에 남기는 것은 챕터 공략도의 **절대 점수**와 그
챕터의 **목표**다 — 경계를 넘는 값은 절대 점수뿐이고 증감은 없다(쌍 단위 확정 설계).
"""

import uuid

import pytest
from sqlalchemy import func, select, text

from app.models import Character, Member, MemberCharacter
from app.models.character.character_stage import CharacterStage
from app.models.member.member_stage_settlement import MemberStageSettlement
from app.services.character import relationship

pytestmark = pytest.mark.asyncio

#: 단계는 **깬 챕터의 번호**라, 정산이 우리 카탈로그의 어느 챕터인지 알아야 한다.
_CHAPTERS = [uuid.UUID(f"{n}1111111-1111-4111-8111-111111111111") for n in (1, 2, 3)]
_CHAPTER = _CHAPTERS[0]


async def _pair(db) -> tuple[int, int]:
    await db.flush()
    character = Character(name="비비안", handle="vivian")
    member = Member(nickname="tester", status="active", email="t@example.com")
    db.add_all([character, member])
    await db.flush()
    db.add(MemberCharacter(member_id=member.id, character_id=character.id))
    db.add_all(
        [
            CharacterStage(character_id=character.id, stage_uid=uid, mode="MISSION", entry_relationship_stage={1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}[number], title=f"{number}장", goal=f"{number}장 목표", turn_limit=15, stage_no=number)
            for number, uid in enumerate(_CHAPTERS, start=1)
        ]
    )
    await db.flush()
    return member.id, character.id


async def _apply(
    db,
    member_id,
    character_id,
    *,
    run_id,
    passed=True,
    affinity_score=None,
    affinity_target=None,
):
    return await relationship.apply_settlement(
        db,
        member_id=member_id,
        character_id=character_id,
        run_id=run_id,
        stage_uid=_CHAPTER,
        passed=passed,
        affinity_score=affinity_score,
        affinity_target=affinity_target,
    )


async def _pair_row(db):
    """이 쌍의 원장 행. `populate_existing` 으로 읽은 값이 인메모리 인스턴스에도 실린다."""
    return await db.scalar(select(MemberCharacter))


async def test_replaying_one_run_does_not_advance_twice(db):
    member_id, character_id = await _pair(db)

    assert await _apply(db, member_id, character_id, run_id="run-1") is True
    assert await relationship.get_stage(db, member_id=member_id, character_id=character_id) == 1

    # 같은 run 이 다시 도착한다 — 두 경로가 같은 판을 정산할 수 있다.
    assert await _apply(db, member_id, character_id, run_id="run-1") is False
    assert await relationship.get_stage(db, member_id=member_id, character_id=character_id) == 1

    rows = await db.scalar(
        select(func.count()).select_from(MemberStageSettlement)
    )
    assert rows == 1


async def test_a_pass_writes_the_absolute_score_and_adds_the_target_to_the_offset(db):
    """경계를 넘는 값은 절대 점수다 — score 는 덮어쓰고 offset 에만 target 을 더한다."""
    member_id, character_id = await _pair(db)

    assert (
        await _apply(
            db,
            member_id,
            character_id,
            run_id="run-1",
            affinity_score=42,
            affinity_target=60,
        )
        is True
    )

    pair = await _pair_row(db)
    assert pair.affinity_score == 42
    assert pair.affinity_offset == 60
    assert pair.affinity_stage_targets == {str(_CHAPTER): 60}


async def test_replaying_a_settlement_does_not_add_the_target_twice(db):
    """offset 이 더하기여도 멱등하다 — 같은 run 은 함수 첫머리에서 빠진다."""
    member_id, character_id = await _pair(db)
    await _apply(
        db, member_id, character_id, run_id="run-1", affinity_score=42, affinity_target=60
    )

    assert (
        await _apply(
            db,
            member_id,
            character_id,
            run_id="run-1",
            affinity_score=42,
            affinity_target=60,
        )
        is False
    )

    pair = await _pair_row(db)
    assert pair.affinity_score == 42 and pair.affinity_offset == 60
    assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == 1


async def test_a_pass_without_a_target_only_writes_the_score(db):
    """옛 계약의 정산에는 목표가 없다 — offset 은 그대로 두고 score 만 쓴다."""
    member_id, character_id = await _pair(db)

    assert (
        await _apply(db, member_id, character_id, run_id="run-1", affinity_score=42) is True
    )

    pair = await _pair_row(db)
    assert pair.affinity_score == 42 and pair.affinity_offset == 0


async def test_a_failed_settlement_moves_neither_the_score_nor_the_offset(db):
    member_id, character_id = await _pair(db)

    assert (
        await _apply(
            db,
            member_id,
            character_id,
            run_id="run-1",
            passed=False,
            affinity_score=42,
            affinity_target=60,
        )
        is True
    )

    pair = await _pair_row(db)
    assert pair.affinity_score == 0 and pair.affinity_offset == 0


async def test_a_stale_row_in_the_session_does_not_clobber_a_bigger_offset(db):
    """세션에 남은 옛 인스턴스를 믿으면 그 사이 올라간 offset 을 낮은 값으로 덮어쓴다.

    읽고-고쳐-쓰기이므로 원장 행을 `populate_existing` 으로 다시 읽어야 한다.
    """
    member_id, character_id = await _pair(db)
    pair = await _pair_row(db)
    assert pair.affinity_offset == 0
    # 다른 경로가 이미 올려 둔 값을 흉내 낸다. ORM 인스턴스는 옛 값을 들고 있다.
    await db.execute(text("UPDATE member_character SET affinity_offset = 40"))

    assert (
        await _apply(
            db,
            member_id,
            character_id,
            run_id="run-late",
            affinity_score=20,
            affinity_target=60,
        )
        is True
    )
    assert pair.affinity_offset == 100


async def test_a_different_run_is_a_new_settlement(db):
    member_id, character_id = await _pair(db)

    assert await _apply(db, member_id, character_id, run_id="run-1") is True
    assert await _apply(db, member_id, character_id, run_id="run-2") is True
    # 둘 다 1장이다 — 정산은 둘 다 새 것이지만 **단계는 1장까지**다.
    assert await relationship.get_stage(db, member_id=member_id, character_id=character_id) == 1

    assert (
        await relationship.apply_settlement(
            db,
            member_id=member_id,
            character_id=character_id,
            run_id="run-3",
            stage_uid=_CHAPTERS[1],
            passed=True,
        )
        is True
    )
    assert await relationship.get_stage(db, member_id=member_id, character_id=character_id) == 2


async def test_clearing_one_chapter_twice_does_not_advance_twice(db):
    """단계는 정산 건수가 아니라 깬 챕터의 번호다.

    ADR-0017 §3 이 재도전을 열었으므로 같은 챕터의 PASS 가 둘일 수 있다.
    """
    member_id, character_id = await _pair(db)

    await _apply(db, member_id, character_id, run_id="run-first")
    await _apply(db, member_id, character_id, run_id="run-again")

    assert await relationship.get_stage(db, member_id=member_id, character_id=character_id) == 1


async def test_a_failed_settlement_is_recorded_but_does_not_advance(db):
    member_id, character_id = await _pair(db)

    assert await _apply(db, member_id, character_id, run_id="run-1", passed=False) is True
    assert await relationship.get_stage(db, member_id=member_id, character_id=character_id) == 0

    row = await db.scalar(select(MemberStageSettlement))
    assert row is not None and row.outcome == "FAIL" and row.run_id == "run-1"
    # 실패도 원장에 남는다 — 재시도가 그 판을 다시 반영하면 안 된다.
    assert await _apply(db, member_id, character_id, run_id="run-1", passed=False) is False


async def test_the_ledger_remembers_which_run_cleared_the_chapter(db):
    """playthrough 를 은퇴시키면 이 값이 `carryoverFromRunId` 로 나간다(ADR-0017 다음 단계)."""
    member_id, character_id = await _pair(db)
    await _apply(db, member_id, character_id, run_id="run-cleared")

    row = await db.scalar(
        select(MemberStageSettlement).where(
            MemberStageSettlement.member_id == member_id,
            MemberStageSettlement.character_id == character_id,
            MemberStageSettlement.stage_uid == _CHAPTER,
            MemberStageSettlement.outcome == "PASS",
        )
    )
    assert row is not None and row.run_id == "run-cleared"
