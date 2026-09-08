from pathlib import Path
from runpy import run_path

from tests.migrations.conftest import _downgrade, _rows, _upgrade

ROOT = Path(__file__).parents[2]


def test_revision_and_seed_exclusions():
    migration = run_path(
        str(ROOT / "alembic/versions/059_durable_call_finalization.py")
    )
    assert migration["down_revision"] == "058_file_store_service_prefix"
    seed = run_path(str(ROOT / "scripts/seed.py"))
    assert {"call_finalization_intent", "chat_run_finalization"} <= set(
        seed["EXCLUDED_TABLES"]
    )


def test_upgrade_downgrade_finalization_schema(migration_db):
    _upgrade("059_durable_call_finalization")
    rows = _rows(
        migration_db,
        "SELECT table_name FROM information_schema.tables WHERE table_name IN ('call_finalization_intent','chat_run_finalization')",
    )
    assert len(rows) == 2
    assert _rows(
        migration_db,
        "SELECT column_name FROM information_schema.columns WHERE table_name='chat_stream_turn' AND column_name='video_chatting_id'",
    )
    _downgrade("058_file_store_service_prefix")
    assert not _rows(
        migration_db,
        "SELECT table_name FROM information_schema.tables WHERE table_name='chat_run_finalization'",
    )
