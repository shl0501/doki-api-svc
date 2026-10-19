import importlib.util
import json
from pathlib import Path

from sqlalchemy import create_engine, text


def test_four_action_labels_update_defaults_and_keep_operator_edits(monkeypatch):
    path = Path(__file__).parents[2] / "alembic/versions/146_four_action_tab_labels.py"
    spec = importlib.util.spec_from_file_location("four_action_tab_labels", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    categories = [
        {"id": "aegyo", "title": {"ko": "애교"}},
        {"id": "touch", "title": {"ko": "장난", "en": "Playful", "es": "내가 바꾼 이름"}},
        {"id": "allure", "title": {"ko": "포즈", "en": "Pose"}},
        {"id": "private", "title": {"ko": "스페셜"}},
    ]
    engine = create_engine("sqlite+pysqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE app_config (key TEXT PRIMARY KEY, value TEXT)"))
        connection.execute(
            text("INSERT INTO app_config (key, value) VALUES (:key, :value)"),
            {"key": "action.categories", "value": json.dumps(categories, ensure_ascii=False)},
        )
        monkeypatch.setattr(module.op, "get_bind", lambda: connection)
        module.upgrade()
        updated = json.loads(connection.execute(text("SELECT value FROM app_config")).scalar_one())
        assert [item["id"] for item in updated] == ["aegyo", "touch", "allure", "private"]
        assert updated[1]["title"] == {
            "ko": "상호작용", "en": "Interaction", "es": "내가 바꾼 이름"
        }
        assert updated[2]["title"] == {"ko": "매력", "en": "Charm"}
        module.downgrade()
        restored = json.loads(connection.execute(text("SELECT value FROM app_config")).scalar_one())
        assert restored == categories
