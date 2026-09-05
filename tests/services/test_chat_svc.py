"""열 챕터는 우리 단계와 우리 카탈로그로 고른다(ADR-0017).

이 파일은 원래 `pick_chapter` 를 검사했다 — chat-svc journey 의 `chapters[].status`
(AVAILABLE/IN_PROGRESS/FAILED)에서 고르던 함수다. 관계 진행의 정본이 api-svc 로 오면서
저쪽 카드 상태를 보지 않는다. 게이트 챕터는 선형이고 단계는 깬 개수라, 단계 `n` 인
사용자가 도전할 것은 `n + 1` 번째 게이트 챕터다.
"""

import pytest

from app.models import Character, Voice
from app.models.character.character_chapter import CharacterChapter
from app.services.character import chapter_catalog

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
