from __future__ import annotations

import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


LEGACY_REVISION = "039_voice_set"
RUNTIME_REVISION = "040_character_uid_runtime"


def _insert_character(connection: psycopg.Connection) -> int:
    voice_id = connection.execute(
        "INSERT INTO voice (description) VALUES ('uid runtime test') RETURNING id"
    ).fetchone()[0]
    return connection.execute(
        "INSERT INTO character "
        "(voice_id, name, handle, chat_character_id, character_uid) "
        "VALUES (%s, 'UID runtime', 'uid-runtime', 'legacy-slug', gen_random_uuid()) "
        "RETURNING id",
        (voice_id,),
    ).fetchone()[0]


def test_upgrade_removes_chat_identity_without_losing_ledger_data(migration_db):
    _upgrade(LEGACY_REVISION)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        character_id = _insert_character(connection)
        connection.execute(
            "INSERT INTO character_chapter "
            "(chapter_uid, character_id, number, chat_chapter_id, title) "
            "VALUES (gen_random_uuid(), %s, 1, 'preserved-slug', 'Preserved')",
            (character_id,),
        )

    legacy_columns = {
        row["column_name"]
        for row in _rows(
            migration_db,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'character'",
        )
    }
    legacy_character = _rows(
        migration_db, "SELECT * FROM character WHERE id = %s" % character_id
    )[0]

    _upgrade(RUNTIME_REVISION)

    character_columns = {
        row["column_name"]
        for row in _rows(
            migration_db,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'character'",
        )
    }
    assert character_columns == legacy_columns - {"chat_character_id"}
    character = _rows(
        migration_db, "SELECT * FROM character WHERE id = %s" % character_id
    )[0]
    assert character == {
        key: value
        for key, value in legacy_character.items()
        if key != "chat_character_id"
    }

    chapter_columns = {
        row["column_name"]: row
        for row in _rows(
            migration_db,
            "SELECT column_name, data_type, is_nullable "
            "FROM information_schema.columns WHERE table_name = 'character_chapter'",
        )
    }
    assert "chat_chapter_id" not in chapter_columns
    assert chapter_columns["chapter_slug"] == {
        "column_name": "chapter_slug",
        "data_type": "text",
        "is_nullable": "YES",
    }
    assert _rows(
        migration_db,
        "SELECT chapter_slug FROM character_chapter WHERE character_id = %s" % character_id,
    ) == [{"chapter_slug": "preserved-slug"}]

    with psycopg.connect(migration_db, autocommit=True) as connection:
        for number, slug in enumerate(
            (None, "", "duplicate", "duplicate", "x" * 1000), start=2
        ):
            connection.execute(
                "INSERT INTO character_chapter "
                "(chapter_uid, character_id, number, chapter_slug) "
                "VALUES (gen_random_uuid(), %s, %s, %s)",
                (character_id, number, slug),
            )

    assert _rows(
        migration_db,
        "SELECT chapter_slug FROM character_chapter WHERE character_id = %s "
        "ORDER BY number" % character_id,
    ) == [
        {"chapter_slug": "preserved-slug"},
        {"chapter_slug": None},
        {"chapter_slug": ""},
        {"chapter_slug": "duplicate"},
        {"chapter_slug": "duplicate"},
        {"chapter_slug": "x" * 1000},
    ]
    assert _rows(
        migration_db,
        "SELECT conname FROM pg_constraint "
        "WHERE conrelid = 'character_chapter'::regclass "
        "AND pg_get_constraintdef(oid) ILIKE '%chapter_slug%'",
    ) == []
    assert _rows(
        migration_db,
        "SELECT indexname FROM pg_indexes WHERE tablename = 'character_chapter' "
        "AND indexdef ILIKE '%chapter_slug%'",
    ) == []


def test_downgrade_sanitizes_incompatible_slug_metadata_and_restores_legacy_schema(
    migration_db,
):
    _upgrade(RUNTIME_REVISION)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        character_id = _insert_character_after_runtime_upgrade(connection)
        for row_id, number, slug in (
            (101, 1, "duplicate"),
            (102, 2, "duplicate"),
            (103, 3, "x" * 201),
        ):
            connection.execute(
                "INSERT INTO character_chapter "
                "(id, chapter_uid, character_id, number, chapter_slug) "
                "VALUES (%s, gen_random_uuid(), %s, %s, %s)",
                (row_id, character_id, number, slug),
            )

    _downgrade(LEGACY_REVISION)

    character_chat_column = _rows(
        migration_db,
        "SELECT data_type, character_maximum_length, is_nullable "
        "FROM information_schema.columns "
        "WHERE table_name = 'character' AND column_name = 'chat_character_id'",
    )
    assert character_chat_column == [
        {
            "data_type": "character varying",
            "character_maximum_length": 100,
            "is_nullable": "YES",
        }
    ]
    assert _rows(
        migration_db,
        "SELECT chat_character_id FROM character WHERE id = %s" % character_id,
    ) == [{"chat_character_id": None}]

    chapter_columns = _rows(
        migration_db,
        "SELECT column_name, data_type, character_maximum_length, is_nullable "
        "FROM information_schema.columns WHERE table_name = 'character_chapter' "
        "AND column_name IN ('chat_chapter_id', 'chapter_slug')",
    )
    assert chapter_columns == [
        {
            "column_name": "chat_chapter_id",
            "data_type": "character varying",
            "character_maximum_length": 200,
            "is_nullable": "YES",
        }
    ]
    assert _rows(
        migration_db,
        "SELECT id, chat_chapter_id FROM character_chapter ORDER BY id",
    ) == [
        {"id": 101, "chat_chapter_id": "duplicate"},
        {"id": 102, "chat_chapter_id": None},
        {"id": 103, "chat_chapter_id": None},
    ]
    assert _rows(
        migration_db,
        "SELECT conname FROM pg_constraint "
        "WHERE conrelid = 'character_chapter'::regclass "
        "AND conname = 'uq_character_chapter_chat_id'",
    ) == [{"conname": "uq_character_chapter_chat_id"}]
    assert _rows(
        migration_db,
        "SELECT conname FROM pg_constraint "
        "WHERE conrelid = 'character'::regclass "
        "AND conname = 'uq_character_chat_character_id'",
    ) == [{"conname": "uq_character_chat_character_id"}]


def _insert_character_after_runtime_upgrade(connection: psycopg.Connection) -> int:
    voice_id = connection.execute(
        "INSERT INTO voice (description) VALUES ('uid downgrade test') RETURNING id"
    ).fetchone()[0]
    return connection.execute(
        "INSERT INTO character (voice_id, name, handle, character_uid) "
        "VALUES (%s, 'UID downgrade', 'uid-downgrade', gen_random_uuid()) RETURNING id",
        (voice_id,),
    ).fetchone()[0]
