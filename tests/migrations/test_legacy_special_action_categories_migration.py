from pathlib import Path
from runpy import run_path

from sqlalchemy import create_engine, text


ROOT = Path(__file__).parents[2]


def test_legacy_seoyeon_actions_are_backfilled_and_reversible(monkeypatch):
    migration = run_path(
        str(ROOT / "alembic/versions/095_classify_legacy_special_actions.py")
    )
    engine = create_engine("sqlite://")

    with engine.begin() as connection:
        connection.execute(
            text(
                """
                CREATE TABLE character_action (
                    id INTEGER PRIMARY KEY,
                    character_id INTEGER NOT NULL,
                    label VARCHAR(50) NOT NULL,
                    action_category VARCHAR(20)
                )
                """
            )
        )
        connection.execute(
            text(
                """
                INSERT INTO character_action
                    (id, character_id, label, action_category)
                VALUES
                    (1, 2, '하트 뿅', NULL),
                    (2, 2, '애교', NULL),
                    (3, 2, '임의 행동', NULL),
                    (4, 2, '윙크', 'sexy'),
                    (5, 3, '하트 뿅', NULL)
                """
            )
        )
        monkeypatch.setattr(migration["op"], "execute", connection.execute)

        migration["upgrade"]()
        rows = connection.execute(
            text("SELECT id, action_category FROM character_action ORDER BY id")
        ).all()
        assert rows == [
            (1, "aegyo"),
            (2, "aegyo"),
            (3, None),
            (4, "sexy"),
            (5, None),
        ]

        migration["downgrade"]()
        rows = connection.execute(
            text("SELECT id, action_category FROM character_action ORDER BY id")
        ).all()
        assert rows == [
            (1, None),
            (2, None),
            (3, None),
            (4, "sexy"),
            (5, None),
        ]
