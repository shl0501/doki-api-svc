import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "156_payment_prepare_entry"
REVISION = "157_character_category"


def _tables(url: str) -> set[str]:
    return {
        row["table_name"]
        for row in _rows(
            url, "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
        )
    }


def test_seeds_four_chips_and_files_only_characters_with_a_known_gender(migration_db):
    _upgrade(BASE)
    with psycopg.connect(migration_db) as db:
        db.execute(
            "INSERT INTO character (id, character_uid, name, gender, is_active) VALUES "
            "(1, gen_random_uuid(), '이서연', '여성', true), "
            "(2, gen_random_uuid(), '이하은', NULL, true), "
            "(3, gen_random_uuid(), '민준', ' 남성 ', true), "
            "(4, gen_random_uuid(), 'Aria', 'Female', true)"
        )
        db.commit()

    _upgrade(REVISION)

    chips = _rows(
        migration_db,
        "SELECT key, labels->>'ko' AS ko, sort_order, is_active FROM character_category ORDER BY sort_order",
    )
    assert [(c["key"], c["ko"]) for c in chips] == [
        ("male", "남자"), ("female", "여자"), ("anime", "애니"), ("other", "기타"),
    ]
    assert all(c["is_active"] for c in chips)
    members = _rows(
        migration_db,
        "SELECT cc.key, m.character_id FROM character_category_member m "
        "JOIN character_category cc ON cc.id = m.category_id ORDER BY cc.key, m.character_id",
    )
    assert [(m["key"], m["character_id"]) for m in members] == [
        ("female", 1), ("female", 4), ("male", 3),
    ]


def test_downgrade_drops_both_tables(migration_db):
    _upgrade(REVISION)

    _downgrade(BASE)

    tables = _tables(migration_db)
    assert "character_category" not in tables
    assert "character_category_member" not in tables
