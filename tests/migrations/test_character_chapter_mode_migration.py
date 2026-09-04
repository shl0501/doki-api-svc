from __future__ import annotations

import psycopg
import pytest
from alembic.script import ScriptDirectory

from tests.migrations.conftest import _alembic_config, _downgrade, _rows, _upgrade


BASE_REVISION = "052_chatting_history_occurred_at"
MODE_REVISION = "052_character_chapter_mode"


def test_revision_extends_latest_main_migration():
    revision = ScriptDirectory.from_config(_alembic_config()).get_revision(MODE_REVISION)

    assert revision.down_revision == BASE_REVISION


def _insert_character_with_chapters(url: str) -> int:
    with psycopg.connect(url, autocommit=True) as connection:
        voice_id = connection.execute(
            "INSERT INTO voice (description) VALUES ('chapter mode test') RETURNING id"
        ).fetchone()[0]
        character_id = connection.execute(
            "INSERT INTO character (voice_id, name, character_uid) "
            "VALUES (%s, 'chapter mode test', gen_random_uuid()) RETURNING id",
            (voice_id,),
        ).fetchone()[0]
        for number in range(1, 5):
            connection.execute(
                "INSERT INTO character_chapter "
                "(chapter_uid, character_id, number, turn_limit) "
                "VALUES (gen_random_uuid(), %s, %s, %s)",
                (character_id, number, 15 if number <= 3 else None),
            )
    return character_id


def test_upgrade_backfills_mode_and_entry_stage(migration_db):
    _upgrade(BASE_REVISION)
    _insert_character_with_chapters(migration_db)

    _upgrade(MODE_REVISION)

    assert _rows(
        migration_db,
        "SELECT number, mode, entry_stage "
        "FROM character_chapter ORDER BY number",
    ) == [
        {"number": 1, "mode": "CHAPTER", "entry_stage": "STRANGER"},
        {"number": 2, "mode": "CHAPTER", "entry_stage": "ACQUAINTANCE"},
        {"number": 3, "mode": "CHAPTER", "entry_stage": "FLIRTING"},
        {"number": 4, "mode": "FREE_CHAT", "entry_stage": "DATING"},
    ]


@pytest.mark.parametrize(
    ("number", "mode", "entry_stage", "turn_limit"),
    [
        (1, "UNKNOWN", "STRANGER", 15),
        (1, "CHAPTER", "DATING", 15),
        (1, "CHAPTER", "STRANGER", None),
        (4, "FREE_CHAT", "DATING", 15),
    ],
)
def test_constraints_reject_invalid_chapter_contract(
    migration_db,
    number,
    mode,
    entry_stage,
    turn_limit,
):
    _upgrade(MODE_REVISION)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        voice_id = connection.execute(
            "INSERT INTO voice (description) VALUES ('invalid chapter test') RETURNING id"
        ).fetchone()[0]
        character_id = connection.execute(
            "INSERT INTO character (voice_id, name, character_uid) "
            "VALUES (%s, 'invalid chapter test', gen_random_uuid()) RETURNING id",
            (voice_id,),
        ).fetchone()[0]

        with pytest.raises(psycopg.errors.CheckViolation):
            connection.execute(
                "INSERT INTO character_chapter "
                "(chapter_uid, character_id, number, mode, entry_stage, turn_limit) "
                "VALUES (gen_random_uuid(), %s, %s, %s, %s, %s)",
                (character_id, number, mode, entry_stage, turn_limit),
            )


def test_downgrade_removes_mode_and_entry_stage(migration_db):
    _upgrade(MODE_REVISION)

    _downgrade(BASE_REVISION)

    assert _rows(
        migration_db,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'character_chapter' "
        "AND column_name IN ('mode', 'entry_stage')",
    ) == []
