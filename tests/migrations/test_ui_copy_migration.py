from tests.migrations.conftest import _downgrade, _rows, _upgrade


def _config(url):
    return {r["key"]: (r["value"], r["is_public"]) for r in _rows(url, "SELECT key, value, is_public FROM app_config")}


def test_adds_empty_public_copy_table(migration_db):
    _upgrade("168_ui_copy")
    assert _config(migration_db)["ui.copy"] == ("{}", True)


def test_downgrade_removes_copy_table(migration_db):
    _upgrade("168_ui_copy")
    _downgrade("167_finalization_failure_cap")
    assert "ui.copy" not in _config(migration_db)
