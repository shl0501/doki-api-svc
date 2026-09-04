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


def _insert_character_with_chapters(
    url: str,
    *,
    turn_limits: tuple[int | None, ...] = (15, 15, 15, None),
) -> int:
    with psycopg.connect(url, autocommit=True) as connection:
        voice_id = connection.execute(
            "INSERT INTO voice (description) VALUES ('chapter mode test') RETURNING id"
        ).fetchone()[0]
        character_id = connection.execute(
            "INSERT INTO character (voice_id, name, character_uid) "
            "VALUES (%s, 'chapter mode test', gen_random_uuid()) RETURNING id",
            (voice_id,),
        ).fetchone()[0]
        for number, turn_limit in enumerate(turn_limits, start=1):
            connection.execute(
                "INSERT INTO character_chapter "
                "(chapter_uid, character_id, number, turn_limit) "
                "VALUES (gen_random_uuid(), %s, %s, %s)",
                (character_id, number, turn_limit),
            )
    return character_id


def test_upgrade_backfills_mode_and_entry_stage(migration_db):
    _upgrade(BASE_REVISION)
    _insert_character_with_chapters(migration_db)

    _upgrade(MODE_REVISION)

    assert _rows(
        migration_db,
        "SELECT number, mode, entry_stage, turn_limit "
        "FROM character_chapter ORDER BY number",
    ) == [
        {"number": 1, "mode": "CHAPTER", "entry_stage": "STRANGER", "turn_limit": 15},
        {"number": 2, "mode": "CHAPTER", "entry_stage": "ACQUAINTANCE", "turn_limit": 15},
        {"number": 3, "mode": "CHAPTER", "entry_stage": "FLIRTING", "turn_limit": 15},
        {"number": 4, "mode": "FREE_CHAT", "entry_stage": "DATING", "turn_limit": None},
    ]


def test_upgrade_backfills_legacy_null_chapter_turn_limits(migration_db):
    _upgrade(BASE_REVISION)
    _insert_character_with_chapters(
        migration_db,
        turn_limits=(None, None, None),
    )

    _upgrade(MODE_REVISION)

    assert _rows(
        migration_db,
        "SELECT number, mode, entry_stage, turn_limit "
        "FROM character_chapter ORDER BY number",
    ) == [
        {"number": 1, "mode": "CHAPTER", "entry_stage": "STRANGER", "turn_limit": 10},
        {"number": 2, "mode": "CHAPTER", "entry_stage": "ACQUAINTANCE", "turn_limit": 10},
        {"number": 3, "mode": "CHAPTER", "entry_stage": "FLIRTING", "turn_limit": 10},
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
