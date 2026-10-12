from tests.migrations.conftest import _downgrade, _rows, _upgrade

BASE = "135_hide_retired_on_web"
REVISION = "136_device_morning_call_alarms"


def _columns(db):
    return {
        row["column_name"]: row["data_type"]
        for row in _rows(
            db,
            "SELECT column_name, data_type FROM information_schema.columns WHERE table_name = 'member_device'",
        )
    }


def test_adds_nullable_alarm_column_and_downgrades(migration_db):
    _upgrade(REVISION)
    assert _columns(migration_db)["morning_call_alarms"] == "jsonb"
    _downgrade(BASE)
    assert "morning_call_alarms" not in _columns(migration_db)
