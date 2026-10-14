import json

import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "141_locale_es"
REVISION = "142_action_categories_es"


def _categories(url: str) -> list[dict]:
    rows = _rows(url, "SELECT value FROM app_config WHERE key = 'action.categories'")
    return json.loads(rows[0]["value"])


def test_upgrade_adds_spanish_to_seeded_tabs(migration_db):
    _upgrade(REVISION)

    titles = {item["id"]: item["title"]["es"] for item in _categories(migration_db)}
    assert titles == {"aegyo": "Ternura", "touch": "Travesuras", "allure": "Pose", "private": "Especial"}


def test_upgrade_keeps_operator_text_and_downgrade_removes_only_ours(migration_db):
    _upgrade(BASE)
    edited = [
        {"id": "aegyo", "title": {"ko": "애교", "es": "Mimos"}, "description": {"ko": "설명"}},
        {"id": "custom", "title": {"ko": "새 탭"}},
    ]
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "UPDATE app_config SET value = %s WHERE key = 'action.categories'",
            (json.dumps(edited, ensure_ascii=False),),
        )

    _upgrade(REVISION)
    upgraded = _categories(migration_db)
    assert upgraded[0]["title"]["es"] == "Mimos"
    assert upgraded[0]["description"]["es"] == "Reacciones ligeras y tiernas."
    assert "es" not in upgraded[1]["title"]

    _downgrade(BASE)
    restored = _categories(migration_db)
    assert restored[0]["title"]["es"] == "Mimos"
    assert "es" not in restored[0]["description"]
