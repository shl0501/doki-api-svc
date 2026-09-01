import runpy
from contextlib import nullcontext
from pathlib import Path

from alembic import context as alembic_context
from alembic.config import Config
import pytest
import sqlalchemy
from sqlalchemy.engine import make_url

from app.config import Settings


def test_default_settings_are_development_safe(monkeypatch):
    monkeypatch.delenv("DEBUG", raising=False)
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)

    settings = Settings()

    assert settings.debug is True


def test_character_chat_settings_defaults():
    from pathlib import Path

    from app.config import Settings

    settings = Settings(_env_file=None)
    assert settings.chat_llm_provider == "gemini"
    assert settings.gemini_model == "gemini-3.1-pro-preview"
    assert settings.gemini_base_url == "https://generativelanguage.googleapis.com/v1beta/openai/"
    assert settings.planner_enabled is True
    assert settings.planner_llm_provider == "grok"
    assert settings.planner_llm_model == "grok-4.20-0309-non-reasoning"
    assert settings.planner_timeout_seconds == 3.0
    assert settings.context_turn_limit == 80
    assert settings.character_data_dir == Path("data/characters")


@pytest.mark.parametrize(
    ("property_name", "expected_driver"),
    [
        ("database_url", "postgresql+asyncpg"),
        ("database_url_sync", "postgresql+psycopg"),
    ],
)
def test_database_urls_round_trip_reserved_components(
    property_name, expected_driver
):
    settings = Settings(
        _env_file=None,
        postgres_host="db.internal",
        postgres_port=6543,
        postgres_user="user:name@tenant/%",
        postgres_password="p@ss:/?#[]%word",
        postgres_db="db/name#fragment:@[]%",
    )

    rendered = getattr(settings, property_name)
    try:
        parsed = make_url(rendered)
    except Exception as error:  # noqa: BLE001 - malformed URLs violate the contract
        pytest.fail(f"database URL did not parse: {type(error).__name__}")

    assert isinstance(rendered, str)
    assert parsed.drivername == expected_driver
    assert parsed.username == "user:name@tenant/%"
    assert parsed.password == "p@ss:/?#[]%word"
    assert parsed.host == "db.internal"
    assert parsed.port == 6543
    assert parsed.database == "db/name#fragment:@[]%"


@pytest.mark.parametrize("offline", [True, False], ids=["offline", "online"])
def test_alembic_env_round_trips_reserved_database_url(
    monkeypatch, offline
):
    settings = Settings(
        _env_file=None,
        postgres_host="db.internal",
        postgres_port=6543,
        postgres_user="user:name@tenant/%",
        postgres_password="p@ss:/?#[]%word",
        postgres_db="db/name#fragment:@[]%",
    )
    config = Config()
    captured: dict[str, str] = {}

    class Connectable:
        def connect(self):
            return nullcontext(object())

    def configure(**kwargs):
        if "url" in kwargs:
            captured["url"] = kwargs["url"]

    def engine_from_config(configuration, **kwargs):
        captured["url"] = configuration["sqlalchemy.url"]
        return Connectable()

    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    monkeypatch.setattr(alembic_context, "config", config, raising=False)
    monkeypatch.setattr(alembic_context, "is_offline_mode", lambda: offline)
    monkeypatch.setattr(alembic_context, "configure", configure)
    monkeypatch.setattr(alembic_context, "begin_transaction", nullcontext)
    monkeypatch.setattr(alembic_context, "run_migrations", lambda: None)
    monkeypatch.setattr(sqlalchemy, "engine_from_config", engine_from_config)

    try:
        runpy.run_path(Path(__file__).parents[1] / "alembic/env.py")
    except ValueError as error:
        pytest.fail(f"Alembic rejected database URL interpolation: {error}")

    assert config.get_main_option("sqlalchemy.url") == settings.database_url_sync
    parsed = make_url(captured["url"])
    assert parsed.drivername == "postgresql+psycopg"
    assert parsed.username == "user:name@tenant/%"
    assert parsed.password == "p@ss:/?#[]%word"
    assert parsed.host == "db.internal"
    assert parsed.port == 6543
    assert parsed.database == "db/name#fragment:@[]%"
