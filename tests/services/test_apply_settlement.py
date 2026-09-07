"""정산 반영은 멱등하다(ADR-0017).

**이 파일이 `member_chapter_settlement` 원장의 존재 이유다.** 호감도 누적은 절대값이 아니라
델타를 더하므로 같은 정산이 두 번 반영되면 두 번 오른다. 정산을 당기는 경로가 둘
(`end_call` 의 동기 호출, 턴 종료 뒤 `schedule_finalize`)이라 그 창이 실재한다.
"""

import uuid

import pytest
from sqlalchemy import func, select

from app.models import Character, Member, MemberCharacter, Voice
from app.models.character.character_chapter import CharacterChapter
from app.models.member.member_chapter_settlement import MemberChapterSettlement
from app.services.character import relationship

pytestmark = pytest.mark.asyncio

#: 단계는 **깬 챕터의 번호**라, 정산이 우리 카탈로그의 어느 챕터인지 알아야 한다.
_CHAPTERS = [uuid.UUID(f"{n}1111111-1111-4111-8111-111111111111") for n in (1, 2, 3)]
_CHAPTER = _CHAPTERS[0]


async def _pair(db) -> tuple[int, int]:
    voice = Voice(description="v")
    db.add(voice)
    await db.flush()
    character = Character(voice_id=voice.id, name="비비안", handle="vivian")
    member = Member(nickname="tester", status="active", email="t@example.com")
    db.add_all([character, member])
    await db.flush()
    db.add(MemberCharacter(member_id=member.id, character_id=character.id))
    db.add_all(
        [
            CharacterChapter(
                character_id=character.id,
                chapter_uid=uid,
                number=number,
                mode="CHAPTER",
                entry_stage={1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}[number],
                title=f"{number}장",
                goal=f"{number}장 목표",
                turn_limit=15,
            )
            for number, uid in enumerate(_CHAPTERS, start=1)
        ]
    )
    await db.flush()
    return member.id, character.id


async def _apply(db, member_id, character_id, *, run_id, passed=True, axes=None):
    return await relationship.apply_settlement(
        db,
        member_id=member_id,
        character_id=character_id,
        run_id=run_id,
        chapter_uid=_CHAPTER,
        passed=passed,
        axes=axes,
        affinity_base={"familiarity": 10, "trust": 10, "comfort": 10, "attraction": 5} if axes else None,
    )


async def test_replaying_one_run_does_not_advance_twice(db):
    member_id, character_id = await _pair(db)

    assert await _apply(db, member_id, character_id, run_id="run-1") is True
    assert await relationship.get_stage(db, member_id=member_id, character_id=character_id) == 1

    # 같은 run 이 다시 도착한다 — 두 경로가 같은 판을 정산할 수 있다.
    assert await _apply(db, member_id, character_id, run_id="run-1") is False
    assert await relationship.get_stage(db, member_id=member_id, character_id=character_id) == 1

    rows = await db.scalar(
        select(func.count()).select_from(MemberChapterSettlement)
    )
    assert rows == 1


async def test_replaying_one_run_does_not_accumulate_affinity_twice(db):
    member_id, character_id = await _pair(db)
    await relationship.start_run(
        db,
        member_id=member_id,
        character_id=character_id,
        axes={"familiarity": 10, "trust": 10, "comfort": 10, "attraction": 5},
    )
    axes = {"familiarity": 14, "trust": 12, "comfort": 10, "attraction": 5}

    assert await _apply(db, member_id, character_id, run_id="run-1", axes=axes) is True
    after_first = await relationship.get_affinity(
        db, member_id=member_id, character_id=character_id
    )
    assert after_first["familiarity"] == 4 and after_first["trust"] == 2

    assert await _apply(db, member_id, character_id, run_id="run-1", axes=axes) is False
    assert (
        await relationship.get_affinity(
            db, member_id=member_id, character_id=character_id
        )
        == after_first
    )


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
            chapter_uid=_CHAPTERS[1],
            passed=True,
            axes=None,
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

    row = await db.scalar(select(MemberChapterSettlement))
    assert row is not None and row.outcome == "FAIL" and row.run_id == "run-1"
    # 실패도 원장에 남는다 — 재시도가 그 판을 다시 반영하면 안 된다.
    assert await _apply(db, member_id, character_id, run_id="run-1", passed=False) is False


async def test_the_ledger_remembers_which_run_cleared_the_chapter(db):
    """playthrough 를 은퇴시키면 이 값이 `carryoverFromRunId` 로 나간다(ADR-0017 다음 단계)."""
    member_id, character_id = await _pair(db)
    await _apply(db, member_id, character_id, run_id="run-cleared")

    row = await db.scalar(
        select(MemberChapterSettlement).where(
            MemberChapterSettlement.member_id == member_id,
            MemberChapterSettlement.character_id == character_id,
            MemberChapterSettlement.chapter_uid == _CHAPTER,
            MemberChapterSettlement.outcome == "PASS",
        )
    )
    assert row is not None and row.run_id == "run-cleared"
