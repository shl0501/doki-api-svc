"""열 챕터는 우리 단계와 우리 카탈로그로 고른다(ADR-0017).

이 파일은 원래 `pick_chapter` 를 검사했다 — chat-svc journey 의 `chapters[].status`
(AVAILABLE/IN_PROGRESS/FAILED)에서 고르던 함수다. 관계 진행의 정본이 api-svc 로 오면서
저쪽 카드 상태를 보지 않는다. 게이트 챕터는 선형이고 단계는 깬 개수라, 단계 `n` 인
사용자가 도전할 것은 `n + 1` 번째 게이트 챕터다.
"""

import uuid

import pytest

from app.models import Character, Member, MemberCharacter, Voice
from app.models.character.character_chapter import CharacterChapter
from app.services.character import chapter_catalog, chat_svc, relationship

pytestmark = pytest.mark.asyncio


async def _character_with_chapters(db, *, gated: int = 3, free: int = 1) -> Character:
    voice = Voice(description="test voice")
    db.add(voice)
    await db.flush()
    character = Character(voice_id=voice.id, name="비비안", handle="vivian")
    db.add(character)
    await db.flush()
    stages = {1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}
    rows = [
        CharacterChapter(
            character_id=character.id,
            number=number,
            mode="CHAPTER",
            entry_stage=stages[number],
            title=f"{number}장",
            goal=f"{number}장 목표",
            turn_limit=15,
        )
        for number in range(1, gated + 1)
    ]
    rows += [
        CharacterChapter(
            character_id=character.id,
            number=gated + offset,
            mode="FREE_CHAT",
            entry_stage="DATING",
            title="통화",
            goal="통화",
            turn_limit=None,
        )
        for offset in range(1, free + 1)
    ]
    db.add_all(rows)
    await db.flush()
    return character


async def test_stage_zero_opens_the_first_gated_chapter(db):
    character = await _character_with_chapters(db)
    chapter = await chapter_catalog.chapter_for_stage(db, character.id, 0)
    assert chapter is not None and chapter.number == 1


async def test_each_cleared_chapter_moves_to_the_next(db):
    character = await _character_with_chapters(db)
    for stage, expected in ((1, 2), (2, 3)):
        chapter = await chapter_catalog.chapter_for_stage(db, character.id, stage)
        assert chapter is not None and chapter.number == expected


async def test_clearing_every_gate_opens_free_chat(db):
    character = await _character_with_chapters(db)
    chapter = await chapter_catalog.chapter_for_stage(db, character.id, 3)
    assert chapter is not None
    # 판별자는 `mode` 가 아니라 턴 예산의 부재다 — chat-svc 규약과 같은 기준이다.
    assert chapter.turn_limit is None


async def test_no_free_chat_row_means_nothing_to_open(db):
    character = await _character_with_chapters(db, free=0)
    assert await chapter_catalog.chapter_for_stage(db, character.id, 3) is None


async def test_character_without_chapters_opens_nothing(db):
    voice = Voice(description="v")
    db.add(voice)
    await db.flush()
    character = Character(voice_id=voice.id, name="빈 캐릭터", handle="empty")
    db.add(character)
    await db.flush()

    assert await chapter_catalog.chapter_for_stage(db, character.id, 0) is None


# ─────────────────────── 조상(carryoverFromRunId) ───────────────────────
#
# chat-svc 가 playthrough 를 은퇴하면 "어느 run 에서 이어받나"를 스스로 계산할 수 없다.
# 그 값을 우리가 실어 보내고, 출처는 정산 원장이다(ADR-0017).


async def _member(db) -> int:
    member = Member(nickname="tester", status="active", email="t@example.com")
    db.add(member)
    await db.flush()
    return member.id


async def _clear(db, member_id, character, number, run_id):
    """그 챕터를 깬 것으로 원장에 남긴다."""
    chapter = await chapter_catalog.chapter_for_stage(db, character.id, number - 1)
    assert chapter is not None
    await relationship.apply_settlement(
        db,
        member_id=member_id,
        character_id=character.id,
        run_id=run_id,
        chapter_uid=chapter.chapter_uid,
        passed=True,
        axes=None,
    )


async def test_first_chapter_has_no_ancestor(db):
    character = await _character_with_chapters(db)
    member_id = await _member(db)
    db.add(MemberCharacter(member_id=member_id, character_id=character.id))
    await db.flush()

    picked = await chat_svc.resolve_next_chapter(db, member_id, character.id)
    assert picked is not None and picked.carryover_from_run_id is None


async def test_second_chapter_inherits_the_run_that_cleared_the_first(db):
    character = await _character_with_chapters(db)
    member_id = await _member(db)
    db.add(MemberCharacter(member_id=member_id, character_id=character.id))
    await db.flush()
    await _clear(db, member_id, character, 1, "run-ch1")

    picked = await chat_svc.resolve_next_chapter(db, member_id, character.id)
    first = await chapter_catalog.chapter_for_stage(db, character.id, 1)
    assert picked is not None
    assert picked.chapter_uid == str(first.chapter_uid)
    assert picked.carryover_from_run_id == "run-ch1"


async def test_the_latest_pass_wins_so_a_replay_reparents(db):
    """다시 하기가 회차 축을 대신한다 — 최신 PASS 가 곧 이번 회차 것이다."""
    character = await _character_with_chapters(db)
    member_id = await _member(db)
    db.add(MemberCharacter(member_id=member_id, character_id=character.id))
    await db.flush()
    await _clear(db, member_id, character, 1, "run-ch1-old")
    # 같은 챕터를 다시 깼다(다른 run).
    await _clear(db, member_id, character, 1, "run-ch1-new")

    picked = await chat_svc.resolve_next_chapter(db, member_id, character.id)
    assert picked is not None and picked.carryover_from_run_id == "run-ch1-new"


async def test_free_chat_carries_no_ancestor(db):
    """통화는 계보를 스스로 만든다 — 실어 보내면 chat-svc 가 400 을 낸다."""
    character = await _character_with_chapters(db)
    member_id = await _member(db)
    db.add(MemberCharacter(member_id=member_id, character_id=character.id))
    await db.flush()
    for number, run_id in ((1, "run-ch1"), (2, "run-ch2"), (3, "run-ch3")):
        await _clear(db, member_id, character, number, run_id)

    picked = await chat_svc.resolve_next_chapter(db, member_id, character.id)
    free = await chapter_catalog.chapter_for_stage(db, character.id, 3)
    assert picked is not None
    assert picked.chapter_uid == str(free.chapter_uid)
    assert picked.carryover_from_run_id is None
