from tests.migrations.conftest import _downgrade, _rows, _upgrade


def _columns(url):
    return {
        row["column_name"]
        for row in _rows(
            url,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name='chat_run_finalization' "
            "AND column_name IN ('first_failed_at','cap_failure_count','closed_reason')",
        )
    }


def test_failure_cap_columns_upgrade_and_downgrade(migration_db):
    _upgrade("167_finalization_failure_cap")
    assert _columns(migration_db) == {"first_failed_at", "cap_failure_count", "closed_reason"}
    _downgrade("166_shorts_post_captions")
    assert _columns(migration_db) == set()
