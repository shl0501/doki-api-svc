"""154: 쇼츠 원본 7편의 빈 크기를 채운다 — 비어 있고 자산 폴더가 맞을 때만."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, text

MIGRATION_PATH = Path(__file__).resolve().parents[2] / "alembic/versions/154_shorts_media_size.py"


def _migration():
    spec = importlib.util.spec_from_file_location("shorts_media_size_154", MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(step: str, rows: list[tuple]) -> dict[tuple[int, str], tuple]:
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE file_store (id INTEGER PRIMARY KEY, media_id INTEGER, variant_type TEXT, "
            "key TEXT, width INTEGER, height INTEGER)"
        ))
        for row in rows:
            conn.execute(text(
                "INSERT INTO file_store (media_id, variant_type, key, width, height) "
                "VALUES (:m, :v, :k, :w, :h)"
            ), dict(zip("mvkwh", row)))
        module = _migration()
        module.op = Operations(MigrationContext.configure(conn))
        getattr(module, step)()
        out = conn.execute(text("SELECT media_id, variant_type, width, height FROM file_store")).all()
    return {(m, v): (w, h) for m, v, w, h in out}


KEY = "protected/characters/8/94e32ee43e414eb181953f10afb562f3/original.mp4"


def test_fills_only_empty_matching_originals():
    got = _run("upgrade", [
        (1730, "original", KEY, None, None),
        (1730, "thumb", KEY.replace("original.mp4", "thumb.jpg"), None, None),
        # 같은 번호라도 다른 자산이면 건드리지 않는다.
        (1729, "original", "protected/characters/8/other/original.mp4", None, None),
        # 이미 크기가 있으면 덮지 않는다.
        (1748, "original", "protected/characters/5/30124d8702324958896c6ccfbd2fa9f7/original.mp4", 100, 200),
    ])
    assert got[(1730, "original")] == (720, 1264)
    assert got[(1730, "thumb")] == (None, None)
    assert got[(1729, "original")] == (None, None)
    assert got[(1748, "original")] == (100, 200)


def test_downgrade_clears_only_values_it_wrote():
    got = _run("downgrade", [
        (1730, "original", KEY, 720, 1264),
        (1749, "original", "protected/characters/5/99a604910e8346ec843d5664d4a208fc/original.mp4", 600, 600),
    ])
    assert got[(1730, "original")] == (None, None)
    assert got[(1749, "original")] == (600, 600)
