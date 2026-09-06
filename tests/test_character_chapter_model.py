import uuid

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from app.api.schemas.chapter import ChapterItem
from app.models.character.character import Character
from app.models.character.character_chapter import (
    ChapterEntryStage,
    ChapterMode,
    CharacterChapter,
)
from app.models.media.voice import Voice


async def test_models_issue_uuid_identity_and_allow_empty_catalog_content(db):
    voice = Voice(description="chapter model test")
    db.add(voice)
    await db.flush()
    character = Character(voice_id=voice.id, name="테스트")
    db.add(character)
    await db.flush()
    chapters = [
        CharacterChapter(character_id=character.id, number=1, mode="CHAPTER", entry_stage="STRANGER", chapter_slug=None, turn_limit=15),
        CharacterChapter(character_id=character.id, number=2, mode="CHAPTER", entry_stage="ACQUAINTANCE", chapter_slug="", turn_limit=15),
        CharacterChapter(character_id=character.id, number=3, mode="CHAPTER", entry_stage="FLIRTING", chapter_slug="duplicate", turn_limit=15),
        CharacterChapter(character_id=character.id, number=4, mode="FREE_CHAT", entry_stage="DATING", chapter_slug="duplicate"),
        CharacterChapter(character_id=character.id, number=5, mode="FREE_CHAT", entry_stage="DATING", chapter_slug="x" * 1000),
    ]
    db.add_all(chapters)
    await db.flush()

    assert isinstance(character.character_uid, uuid.UUID)
    assert all(isinstance(chapter.chapter_uid, uuid.UUID) for chapter in chapters)
    assert [chapter.chapter_slug for chapter in chapters] == [
        None,
        "",
        "duplicate",
        "duplicate",
        "x" * 1000,
    ]
    assert chapters[0].title is None
    assert chapters[0].goal is None
    assert chapters[0].turn_limit == 15


async def test_chapter_contract_rejects_null_turn_limit_for_progression(db):
    voice = Voice(description="chapter constraint test")
    character = Character(voice=voice, name="테스트")
    character.chapters.append(
        CharacterChapter(
            number=1,
            mode="CHAPTER",
            entry_stage="STRANGER",
            turn_limit=None,
        )
    )
    db.add(character)

    with pytest.raises(IntegrityError):
        await db.flush()


def test_chapter_model_exposes_final_constraints():
    character_table = inspect(Character).local_table
    table = inspect(CharacterChapter).local_table

    assert "chat_character_id" not in character_table.c
    assert character_table.c.character_uid.unique is True
    assert table.c.chapter_uid.unique is True
    assert table.c.chapter_slug.type.length is None
    assert table.c.chapter_slug.nullable is True
    assert table.c.mode.nullable is False
    assert table.c.entry_stage.nullable is False
    assert ChapterMode.CHAPTER == "CHAPTER"
    assert ChapterMode.FREE_CHAT == "FREE_CHAT"
    assert ChapterEntryStage.STRANGER == "STRANGER"
    assert ChapterEntryStage.ACQUAINTANCE == "ACQUAINTANCE"
    assert ChapterEntryStage.FLIRTING == "FLIRTING"
    assert ChapterEntryStage.DATING == "DATING"
    assert next(iter(table.c.character_id.foreign_keys)).ondelete == "CASCADE"
    assert {constraint.name for constraint in table.constraints} >= {
        "uq_character_chapter_number",
        "ck_character_chapter_number",
        "ck_character_chapter_turn_limit",
        "ck_character_chapter_mode",
        "ck_character_chapter_entry_stage",
        "ck_character_chapter_mode_contract",
    }
    assert all(
        "chapter_slug" not in constraint.columns
        for constraint in table.constraints
    )


def test_public_chapter_dto_exposes_mode_and_nullable_slug_metadata():
    chapter_uid = uuid.UUID("495aea8d-fd46-474b-a1b3-62d718020e03")
    long_slug = "x" * 1000
    chapter = ChapterItem(
        number=1,
        chapter_uid=chapter_uid,
        chapter_slug=None,
        title="첫 만남",
        goal="인사하기",
        turn_limit=10,
        mode="CHAPTER",
        entry_stage="STRANGER",
    )
    long_slug_chapter = ChapterItem(
        number=2,
        chapter_uid=uuid.UUID("e9558ae6-4120-4e5c-a683-9d578d428cf6"),
        chapter_slug=long_slug,
        title="두 번째 만남",
        goal="대화하기",
        turn_limit=10,
        mode="CHAPTER",
        entry_stage="ACQUAINTANCE",
    )
    serialized = chapter.model_dump(mode="json", by_alias=True)
    long_slug_serialized = long_slug_chapter.model_dump(mode="json", by_alias=True)

    assert serialized["chapterUid"] == str(chapter_uid)
    assert serialized["chapterSlug"] is None
    assert serialized["mode"] == "CHAPTER"
    assert serialized["entryStage"] == "STRANGER"
    assert long_slug_serialized["chapterSlug"] == long_slug
    assert "chatChapterId" not in serialized
