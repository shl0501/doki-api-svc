from sqlalchemy import create_engine, inspect

from app.config import get_settings
from app.db.base import Base
from tests.migrations.conftest import _downgrade, _rows, _upgrade


def test_pick_guide_columns_match_the_model_and_roll_back(migration_db):
    _upgrade("110_clip_pick_guide")
    engine = create_engine(get_settings().database_url_sync)
    try:
        columns = {c["name"]: c for c in inspect(engine).get_columns("character_clip")}
        checks = {c["name"] for c in inspect(engine).get_check_constraints("character_clip")}
    finally:
        engine.dispose()
    expected = Base.metadata.tables["character_clip"]
    assert set(columns) == set(expected.c.keys())
    for name in ("use_when", "pick_role"):
        assert columns[name]["nullable"] is True
    assert "ck_character_clip_pick_role" in checks
    _downgrade("109_register_yoon_chaerin")
    assert {r["column_name"] for r in _rows(migration_db,
        "SELECT column_name FROM information_schema.columns WHERE table_name='character_clip'")} >= {"clip_key"}
    assert not _rows(migration_db,
        "SELECT 1 FROM information_schema.columns WHERE table_name='character_clip' AND column_name='use_when'")
