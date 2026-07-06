from app.config import Settings


def test_default_settings_are_development_safe(monkeypatch):
    monkeypatch.delenv("DEBUG", raising=False)
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.delenv("ALLOWED_HOSTS", raising=False)

    settings = Settings()

    assert settings.debug is True