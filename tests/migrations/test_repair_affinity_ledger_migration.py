"""083 수리 마이그레이션이 누락된 공략도 원장 체인을 복원하는지 확인한다.

PostgreSQL 이 필요하다(`MIGRATION_TEST_DATABASE_URL`). 통합 환경에서 돈다.
"""

from __future__ import annotations

from sqlalchemy import create_engine, inspect

from alembic import command
from app.config import get_settings
from tests.migrations.conftest import _alembic_config, _rows, _upgrade

AXIS_COLUMNS = (
    "affinity_familiarity",
    "affinity_trust",
    "affinity_comfort",
    "affinity_attraction",
    "affinity_updated_at",
)

LEDGER_COLUMNS = (
    "affinity_score",
    "affinity_offset",
    "affinity_stage_targets",
    "affinity_last_turn",
    "affinity_run_id",
)

REPAIR_REVISION = "083_repair_affinity_ledger"


def _member_character_columns() -> dict[str, dict]:
    engine = create_engine(get_settings().database_url_sync)
    try:
        return {c["name"]: c for c in inspect(engine).get_columns("member_character")}
    finally:
        engine.dispose()


def _finalization_has_affinity_base() -> bool:
    engine = create_engine(get_settings().database_url_sync)
    try:
        columns = inspect(engine).get_columns("chat_run_finalization")
        return any(c["name"] == "affinity_base" for c in columns)
    finally:
        engine.dispose()


def test_upgrade_repairs_a_db_that_reached_082_through_the_old_dag(migration_db):
    # 재배선 전 DAG 사본을 재현한다 — 079 까지만 적용한 뒤 결제 체인이 먼저 적용됐던
    # dev metadata DB 처럼 082 로 stamp 하고 수리 리비전을 올린다.
    _upgrade("079_video_chatting_status_check")
    command.stamp(_alembic_config(), "082_credit_commerce")

    _upgrade(REPAIR_REVISION)

    columns = _member_character_columns()
    assert not set(AXIS_COLUMNS) & set(columns)
    assert not _finalization_has_affinity_base()
    for name in ("affinity_score", "affinity_offset"):
        assert columns[name]["nullable"] is False
        assert columns[name]["type"].__class__.__name__ == "SMALLINT"
    assert columns["affinity_stage_targets"]["type"].__class__.__name__ == "JSONB"
    assert columns["affinity_stage_targets"]["nullable"] is True
    assert columns["affinity_last_turn"]["type"].__class__.__name__ == "INTEGER"
    assert columns["affinity_last_turn"]["nullable"] is True
    assert columns["affinity_run_id"]["type"].__class__.__name__ == "VARCHAR"
    assert columns["affinity_run_id"]["type"].length == 64
    assert columns["affinity_run_id"]["nullable"] is True
    defaults = _rows(
        migration_db,
        "SELECT column_name, column_default FROM information_schema.columns "
        "WHERE table_name = 'member_character' "
        f"AND column_name IN ({', '.join(repr(name) for name in LEDGER_COLUMNS)})",
    )
    assert {row["column_name"]: row["column_default"] for row in defaults} == {
        "affinity_score": "'0'::smallint",
        "affinity_offset": "'0'::smallint",
        "affinity_stage_targets": None,
        "affinity_last_turn": None,
        "affinity_run_id": None,
    }


def test_upgrade_is_a_noop_when_the_full_chain_already_ran(migration_db):
    _upgrade(REPAIR_REVISION)

    columns = _member_character_columns()
    assert not set(AXIS_COLUMNS) & set(columns)
    assert set(LEDGER_COLUMNS) <= set(columns)
