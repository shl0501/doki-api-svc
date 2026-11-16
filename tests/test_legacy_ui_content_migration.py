"""설정 원복의 보존 범위와 정확한 역변환을 실제 SQL로 확인한다."""

import importlib.util
import json
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def test_upgrade_and_downgrade_preserve_private_segments_and_settings(monkeypatch):
    path = Path(__file__).parents[1] / "alembic/versions/195_legacy_ui_content_access.py"
    spec = importlib.util.spec_from_file_location("migration195", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE app_config (key TEXT PRIMARY KEY, value TEXT, is_public BOOLEAN, description TEXT)"))
        original = {
            "content.segments": json.dumps({
                "preview_member_ids": [3], "pilot_member_ids": [4], "new_member_ids": [5],
                "new_member_since": "2026-11-09T18:00:00+09:00",
                "characters": {"1": "new", "2": "existing", "3": "preview", "4": "pilot"},
                "shorts": {"11": "existing", "12": "preview", "13": "pilot"},
            }),
            "android.home_enabled": "true", "android.home_member_ids": "7,8",
            "android.shorts_v2_enabled": "true", "android.shorts_v2_member_ids": "7",
            "android.shorts_play_first_enabled": "true", "android.shorts_play_first_member_ids": "8",
            "android.identity_verification": "true", "ui.copy": '{"문구":{"ko":"보존"}}',
        }
        for key, value in original.items():
            conn.execute(migration.TABLE.insert().values(key=key, value=value, is_public=key.endswith("enabled")))
        monkeypatch.setattr(migration, "op", Operations(MigrationContext.configure(conn)))
        migration.upgrade()
        rows = {r.key: r.value for r in conn.execute(sa.select(migration.TABLE))}
        assert json.loads(rows["content.segments"]) == {
            "preview_member_ids": [3], "pilot_member_ids": [4],
            "characters": {"3": "preview", "4": "pilot"},
            "shorts": {"12": "preview", "13": "pilot"},
        }
        for key, (value, _) in migration.CHANGES.items():
            assert rows[key] == value
        assert rows["ui.copy"] == original["ui.copy"]
        assert migration._row(conn, migration.BACKUP_KEY)["is_public"] is False
        migration.downgrade()
        assert {r.key: r.value for r in conn.execute(sa.select(migration.TABLE))} == original
        # 새로 바뀐 운영 값을 downgrade가 덮지 않는다.
        migration.upgrade()
        conn.execute(migration.TABLE.update().where(migration.TABLE.c.key == "android.home_member_ids").values(value="99"))
        migration.downgrade()
        assert migration._row(conn, "android.home_member_ids")["value"] == "99"
