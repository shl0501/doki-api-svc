"""081 마이그레이션이 쌍 단위 공략도 원장 컬럼을 세우는지 확인한다.

PostgreSQL 이 필요하다(`MIGRATION_TEST_DATABASE_URL`). 통합 환경에서 돈다.
"""

from __future__ import annotations

from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

from app.config import get_settings
from tests.migrations.conftest import _alembic_config, _downgrade, _rows, _upgrade


BASE_REVISION = "080_retire_relationship_axes"
AFFINITY_REVISION = "081_member_character_affinity"

LEDGER_COLUMNS = (
    "affinity_score",
    "affinity_offset",
    "affinity_stage_targets",
    "affinity_last_turn",
    "affinity_run_id",
)


def test_revision_extends_the_axis_retirement():
    revision = ScriptDirectory.from_config(_alembic_config()).get_revision(
        AFFINITY_REVISION
    )

    assert revision.down_revision == BASE_REVISION


def _columns() -> dict[str, dict]:
    engine = create_engine(get_settings().database_url_sync)
    try:
        return {c["name"]: c for c in inspect(engine).get_columns("member_character")}
    finally:
        engine.dispose()


def _defaults(url: str) -> dict[str, str | None]:
    rows = _rows(
        url,
        "SELECT column_name, column_default FROM information_schema.columns "
        "WHERE table_name = 'member_character' "
        f"AND column_name IN ({', '.join(repr(name) for name in LEDGER_COLUMNS)})",
    )
    return {row["column_name"]: row["column_default"] for row in rows}


def test_upgrade_adds_the_ledger_columns(migration_db):
    _upgrade(AFFINITY_REVISION)

    columns = _columns()
    assert set(LEDGER_COLUMNS) <= set(columns)
    # 이번 챕터 점수와 통과 챕터 목표 합은 늘 값이 있다. 0 에서 시작한다.
    for name in ("affinity_score", "affinity_offset"):
        assert columns[name]["nullable"] is False
        assert columns[name]["type"].__class__.__name__ == "SMALLINT"
    # 챕터별 목표와 단조 가드·run 은 아직 모르는 값이라 비어 있을 수 있다.
    assert columns["affinity_stage_targets"]["type"].__class__.__name__ == "JSONB"
    assert columns["affinity_stage_targets"]["nullable"] is True
    assert columns["affinity_last_turn"]["type"].__class__.__name__ == "INTEGER"
    assert columns["affinity_last_turn"]["nullable"] is True
    assert columns["affinity_run_id"]["type"].__class__.__name__ == "VARCHAR"
    assert columns["affinity_run_id"]["type"].length == 64
    assert columns["affinity_run_id"]["nullable"] is True
    # default 는 임시 백필용이 아니라 앞으로도 0 에서 시작한다는 선언이라 떼지 않는다.
    assert _defaults(migration_db) == {
        "affinity_score": "'0'::smallint",
        "affinity_offset": "'0'::smallint",
        "affinity_stage_targets": None,
        "affinity_last_turn": None,
        "affinity_run_id": None,
    }


def test_downgrade_drops_the_ledger_columns(migration_db):
    _upgrade(AFFINITY_REVISION)

    _downgrade(BASE_REVISION)

    assert not set(LEDGER_COLUMNS) & set(_columns())
