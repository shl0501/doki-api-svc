import uuid

from sqlalchemy import inspect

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
    chapter = CharacterChapter(character_id=character.id, number=1)
    db.add(chapter)
    await db.flush()

    assert isinstance(character.character_uid, uuid.UUID)
    assert isinstance(chapter.chapter_uid, uuid.UUID)
    assert chapter.chat_chapter_id is None
    assert chapter.title is None
    assert chapter.goal is None
    assert chapter.turn_limit is None


def test_chapter_model_exposes_final_constraints():
    table = inspect(CharacterChapter).local_table

    assert table.c.chapter_uid.unique is True
    assert next(iter(table.c.character_id.foreign_keys)).ondelete == "CASCADE"
    assert {constraint.name for constraint in table.constraints} >= {
        "uq_character_chapter_number",
        "uq_character_chapter_chat_id",
        "ck_character_chapter_number",
        "ck_character_chapter_turn_limit",
    }
