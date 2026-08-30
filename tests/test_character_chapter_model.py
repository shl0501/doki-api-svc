import uuid
from datetime import UTC, datetime

from sqlalchemy import inspect

from app.api.schemas.admin import (
    AdminChapterSlotResponse,
    AdminCharacterCreate,
    AdminCharacterResponse,
    AdminCharacterUpdate,
)
from app.api.schemas.chapter import ChapterItem, ChapterSyncResponse
from app.models.character.character import Character
from app.models.character.character_chapter import CharacterChapter
from app.models.media.voice import Voice


async def test_models_issue_uuid_identity_and_allow_empty_catalog_content(db):
    voice = Voice(description="chapter model test")
    db.add(voice)
    await db.flush()
    character = Character(voice_id=voice.id, name="테스트")
    db.add(character)
    await db.flush()
    chapters = [
        CharacterChapter(character_id=character.id, number=1, chapter_slug=None),
        CharacterChapter(character_id=character.id, number=2, chapter_slug=""),
        CharacterChapter(character_id=character.id, number=3, chapter_slug="duplicate"),
        CharacterChapter(character_id=character.id, number=4, chapter_slug="duplicate"),
        CharacterChapter(character_id=character.id, number=5, chapter_slug="x" * 1000),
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
    assert chapters[0].turn_limit is None


def test_chapter_model_exposes_final_constraints():
    character_table = inspect(Character).local_table
    table = inspect(CharacterChapter).local_table

    assert "chat_character_id" not in character_table.c
    assert character_table.c.character_uid.unique is True
    assert table.c.chapter_uid.unique is True
    assert table.c.chapter_slug.type.length is None
    assert table.c.chapter_slug.nullable is True
    assert next(iter(table.c.character_id.foreign_keys)).ondelete == "CASCADE"
    assert {constraint.name for constraint in table.constraints} >= {
        "uq_character_chapter_number",
        "ck_character_chapter_number",
        "ck_character_chapter_turn_limit",
    }
    assert all(
        "chapter_slug" not in constraint.columns
        for constraint in table.constraints
    )


def test_admin_character_dtos_do_not_expose_chat_character_id():
    for schema in (AdminCharacterCreate, AdminCharacterUpdate, AdminCharacterResponse):
        assert "chatCharacterId" not in schema.model_json_schema(by_alias=True)["properties"]

    response = AdminCharacterResponse(
        id=1,
        character_uid=uuid.UUID("b505a441-2f48-4616-9c87-d6a16589d7b5"),
        name="한소민",
        handle="han-somin",
        gender="여성",
        age="22",
        job="가수",
        description=None,
        hobby=None,
        likes=None,
        tmi=None,
        voice_id=1,
        is_active=True,
    )

    assert "chatCharacterId" not in response.model_dump(mode="json", by_alias=True)


def test_chapter_dtos_expose_nullable_slug_metadata_and_sync_character_uid():
    chapter_uid = uuid.UUID("495aea8d-fd46-474b-a1b3-62d718020e03")
    long_slug = "x" * 1000
    chapter = ChapterItem(
        number=1,
        chapter_uid=chapter_uid,
        chapter_slug=None,
        title="첫 만남",
        goal="인사하기",
        turn_limit=10,
    )
    long_slug_chapter = ChapterItem(
        number=2,
        chapter_uid=uuid.UUID("e9558ae6-4120-4e5c-a683-9d578d428cf6"),
        chapter_slug=long_slug,
        title="두 번째 만남",
        goal="대화하기",
        turn_limit=10,
    )
    response = ChapterSyncResponse(
        character_uid=uuid.UUID("b505a441-2f48-4616-9c87-d6a16589d7b5"),
        synced_at=datetime(2026, 8, 31, tzinfo=UTC),
        synced=1,
        chat_ready=True,
        chapters=[chapter, long_slug_chapter],
    ).model_dump(mode="json", by_alias=True)

    slot_properties = AdminChapterSlotResponse.model_json_schema(
        by_alias=True, mode="serialization"
    )["properties"]
    assert "chapterSlug" in slot_properties
    assert response["characterUid"] == "b505a441-2f48-4616-9c87-d6a16589d7b5"
    assert response["chatReady"] is True
    assert response["chapters"][0]["chapterUid"] == str(chapter_uid)
    assert response["chapters"][0]["chapterSlug"] is None
    assert response["chapters"][1]["chapterSlug"] == long_slug
    assert "characterId" not in response
    assert "chatCharacterId" not in response
    assert "chatChapterId" not in response["chapters"][0]
