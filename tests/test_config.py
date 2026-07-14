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
