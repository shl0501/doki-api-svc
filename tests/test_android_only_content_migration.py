"""195·196을 연속 적용해 웹·iOS 설정 보존과 정확한 downgrade를 확인한다."""

import importlib.util
import json
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations


def _load(name):
    path = Path(__file__).parents[1] / f"alembic/versions/{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_android_scope_restores_other_platforms_and_reverses_exactly(monkeypatch):
    legacy = _load("195_legacy_ui_content_access")
    android = _load("196_android_only_content_access")
    engine = sa.create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE app_config (key TEXT PRIMARY KEY, value TEXT, is_public BOOLEAN, description TEXT)"))
        original = {
            "content.segments": json.dumps({
                "new_member_since": "2026-11-09T18:00:00+09:00", "new_member_ids": [7],
                "preview_member_ids": [3], "pilot_member_ids": [4],
                "characters": {"1": "new", "2": "existing", "3": "preview", "4": "pilot"},
                "shorts": {"11": "existing", "12": "preview"},
            }),
            "app.identity_verification": "true", "home.ranking_enabled": "true",
            "android.home_enabled": "true", "android.shorts_v2_enabled": "true",
            "android.shorts_play_first_enabled": "true", "android.identity_verification": "true",
            "android.home_member_ids": "7", "android.shorts_v2_member_ids": "7",
            "android.shorts_play_first_member_ids": "7",
        }
        for key, value in original.items():
            conn.execute(legacy.TABLE.insert().values(key=key, value=value, is_public=not key.endswith("member_ids")))
        operations = Operations(MigrationContext.configure(conn))
        monkeypatch.setattr(legacy, "op", operations)
        monkeypatch.setattr(android, "op", operations)

        def rows():
            return {row.key: dict(row._mapping) for row in conn.execute(sa.select(legacy.TABLE))}

        before = rows()
        legacy.upgrade()
        after_legacy = rows()
        android.upgrade()
        after = rows()
        for key in android.RESTORE_KEYS:
            assert after.get(key) == before.get(key)
        for key in ("android.home_enabled", "android.shorts_v2_enabled", "android.shorts_play_first_enabled", "android.identity_verification"):
            assert after[key]["value"] == "false"
        for key in ("android.home_member_ids", "android.shorts_v2_member_ids", "android.shorts_play_first_member_ids"):
            assert after[key]["value"] == ""
        for key, (value, public) in android.CHANGES.items():
            assert after[key]["value"] == value
            assert after[key]["is_public"] is public
        assert after[android.BACKUP_KEY]["is_public"] is False
        android.downgrade()
        assert rows() == after_legacy
        legacy.downgrade()
        assert rows() == before

        # 195 이후 또는 196 이후 운영자가 바꾼 값은 보존한다.
        legacy.upgrade()
        changed = '{"characters":{"99":"preview"}}'
        conn.execute(legacy.TABLE.update().where(legacy.TABLE.c.key == "content.segments").values(value=changed))
        android.upgrade()
        assert rows()["content.segments"]["value"] == changed
        conn.execute(legacy.TABLE.update().where(legacy.TABLE.c.key == "android.content_cohorts_enabled").values(value="true"))
        android.downgrade()
        assert rows()["android.content_cohorts_enabled"]["value"] == "true"
        assert rows()["content.segments"]["value"] == changed
