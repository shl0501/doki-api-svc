import uuid

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from app.api.schemas.chapter import ChapterItem
from app.models.character.character import Character
from app.models.character.character_stage import (
    EntryRelationshipStage,
    StageMode,
    CharacterStage,
)


async def test_models_issue_uuid_identity_and_allow_empty_catalog_content(db):
    await db.flush()
    character = Character(name="테스트")
    db.add(character)
    await db.flush()
    chapters = [
        CharacterStage(character_id=character.id, mode="MISSION", entry_relationship_stage="STRANGER", stage_slug=None, turn_limit=15, stage_no=1),
        CharacterStage(character_id=character.id, mode="MISSION", entry_relationship_stage="ACQUAINTANCE", stage_slug="", turn_limit=15, stage_no=2),
        CharacterStage(character_id=character.id, mode="MISSION", entry_relationship_stage="FLIRTING", stage_slug="duplicate", turn_limit=15, stage_no=3),
        CharacterStage(character_id=character.id, mode="FREE_CHAT", entry_relationship_stage="DATING", stage_slug="duplicate", stage_no=4),
        CharacterStage(character_id=character.id, mode="FREE_CHAT", entry_relationship_stage="DATING", stage_slug="x" * 1000, stage_no=5),
    ]
    db.add_all(chapters)
    await db.flush()

    assert isinstance(character.character_uid, uuid.UUID)
    assert all(isinstance(chapter.stage_uid, uuid.UUID) for chapter in chapters)
    assert [chapter.stage_slug for chapter in chapters] == [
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
    character = Character(name="테스트")
    character.stages.append(
        CharacterStage(mode="MISSION", entry_relationship_stage="STRANGER", turn_limit=None, stage_no=1)
    )
    db.add(character)

    with pytest.raises(IntegrityError):
        await db.flush()


def test_chapter_model_exposes_final_constraints():
    character_table = inspect(Character).local_table
    table = inspect(CharacterStage).local_table

    assert "chat_character_id" not in character_table.c
    assert character_table.c.character_uid.unique is True
    assert any(c.name == "uq_character_stage_uid" for c in table.constraints)
    assert table.c.stage_slug.type.length is None
    assert table.c.stage_slug.nullable is True
    assert table.c.mode.nullable is False
    assert table.c.entry_relationship_stage.nullable is False
    assert StageMode.MISSION == "MISSION"
    assert StageMode.FREE_CHAT == "FREE_CHAT"
    assert EntryRelationshipStage.STRANGER == "STRANGER"
    assert EntryRelationshipStage.ACQUAINTANCE == "ACQUAINTANCE"
    assert EntryRelationshipStage.FLIRTING == "FLIRTING"
    assert EntryRelationshipStage.DATING == "DATING"
    assert next(iter(table.c.character_id.foreign_keys)).ondelete == "CASCADE"
    assert {constraint.name for constraint in table.constraints} >= {
        "uq_character_stage_no",
        "ck_character_stage_no",
        "ck_character_stage_turn_limit",
        "ck_character_stage_mode",
        "ck_character_stage_entry_relationship",
        "ck_character_stage_mode_contract",
    }
    assert all(
        "stage_slug" not in constraint.columns
        for constraint in table.constraints
    )


def test_public_chapter_dto_exposes_mode_and_nullable_slug_metadata():
    stage_uid = uuid.UUID("495aea8d-fd46-474b-a1b3-62d718020e03")
    long_slug = "x" * 1000
    chapter = ChapterItem(
        stage_no=1,
        stage_uid=stage_uid,
        stage_slug=None,
        title="첫 만남",
        goal="인사하기",
        turn_limit=10,
        mode="CHAPTER",
        entry_relationship_stage="STRANGER",
    )
    long_slug_chapter = ChapterItem(
        stage_no=2,
        stage_uid=uuid.UUID("e9558ae6-4120-4e5c-a683-9d578d428cf6"),
        stage_slug=long_slug,
        title="두 번째 만남",
        goal="대화하기",
        turn_limit=10,
        mode="CHAPTER",
        entry_relationship_stage="ACQUAINTANCE",
    )
    serialized = chapter.model_dump(mode="json", by_alias=True)
    long_slug_serialized = long_slug_chapter.model_dump(mode="json", by_alias=True)

    assert serialized["chapterUid"] == str(stage_uid)
    assert serialized["chapterSlug"] is None
    assert serialized["mode"] == "CHAPTER"
    assert serialized["entryStage"] == "STRANGER"
    assert long_slug_serialized["chapterSlug"] == long_slug
    assert "chatChapterId" not in serialized
