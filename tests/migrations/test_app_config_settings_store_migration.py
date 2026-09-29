from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "098_item_audience_rating"
REVISION = "099_app_config_settings_store"

MOVED_ENV = ("PHOTO_COOLDOWN_TURNS", "HIDDEN_CHARACTER_IDS", "CREDIT_BONUS_EXPIRE_DAYS")


def _settings(url: str) -> dict[str, tuple[str, bool]]:
    rows = _rows(url, "SELECT key, value, is_public FROM app_config ORDER BY key")
    return {row["key"]: (row["value"], row["is_public"]) for row in rows}


def test_upgrade_seeds_current_values_and_marks_the_price_public(
    migration_db, monkeypatch
):
    for name in MOVED_ENV:
        monkeypatch.delenv(name, raising=False)

    _upgrade(REVISION)

    assert _settings(migration_db) == {
        "character.hidden_ids": ("1", False),
        "credit.bonus_expire_days": ("0", False),
        "guest.call_limit": ("3", True),
        "guest.shorts_limit": ("3", True),
        "payment.self_cancel_days": ("7", False),
        "photo.cooldown_turns": ("0", False),
        "price.call_action_cost": ("10", True),
        "stage.min_clips": ("10", False),
    }


def test_upgrade_carries_over_values_the_deployment_had_set(migration_db, monkeypatch):
    """env 로 운영하던 값이 코드 기본값과 달랐다면 그 값이 DB 로 넘어와야 한다."""
    monkeypatch.setenv("PHOTO_COOLDOWN_TURNS", "5")
    monkeypatch.setenv("HIDDEN_CHARACTER_IDS", " 1, 8 ")
    monkeypatch.setenv("CREDIT_BONUS_EXPIRE_DAYS", "90")

    _upgrade(REVISION)

    settings = _settings(migration_db)
    assert settings["photo.cooldown_turns"] == ("5", False)
    assert settings["character.hidden_ids"] == ("1,8", False)
    assert settings["credit.bonus_expire_days"] == ("90", False)


def test_upgrade_carries_over_an_explicitly_empty_hidden_list(migration_db, monkeypatch):
    monkeypatch.setenv("HIDDEN_CHARACTER_IDS", "")

    _upgrade(REVISION)

    assert _settings(migration_db)["character.hidden_ids"] == ("", False)


def test_downgrade_restores_the_two_column_table(migration_db, monkeypatch):
    for name in MOVED_ENV:
        monkeypatch.delenv(name, raising=False)
    _upgrade(REVISION)

    _downgrade(BASE)

    assert _rows(
        migration_db,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'app_config' ORDER BY column_name",
    ) == [{"column_name": "key"}, {"column_name": "value"}]
    assert _rows(migration_db, "SELECT key FROM app_config ORDER BY key") == [
        {"key": "price.call_action_cost"}
    ]
