from types import SimpleNamespace

import jwt
import pytest
from app.services.auth.errors import AuthFailed

from app.config import Settings
from app.services.auth import google_auth


def test_google_audiences_preserve_ios_and_add_web():
    settings = Settings(
        _env_file=None,
        google_ios_client_id="ios-client",
        google_web_client_id="web-client",
    )

    assert settings.google_audiences == ("ios-client", "web-client")


def test_google_audiences_include_extra_client_ids():
    """안드로이드 출시 빌드는 다른 웹 클라이언트(dokilabs-shl0501-web)로 토큰을 받는다."""
    settings = Settings(
        _env_file=None,
        google_ios_client_id="ios-client",
        google_web_client_id="web-client",
        google_extra_client_ids="android-web-client, web-client ,",
    )

    assert settings.google_audiences == ("ios-client", "web-client", "android-web-client")


def test_google_audiences_drop_blank_and_duplicate_values():
    blank = Settings(_env_file=None, google_ios_client_id="ios-client", google_web_client_id="")
    duplicate = Settings(
        _env_file=None,
        google_ios_client_id="same-client",
        google_web_client_id="same-client",
    )

    assert blank.google_audiences == ("ios-client",)
    assert duplicate.google_audiences == ("same-client",)


@pytest.mark.asyncio
async def test_verify_google_preserves_security_options_without_sensitive_logs(monkeypatch, caplog):
    seen = {}
    caplog.set_level("INFO")

    class FakeJwks:
        def get_signing_key_from_jwt(self, _token):
            return SimpleNamespace(key=object())

    def fake_decode(_token, _key, **kwargs):
        seen.update(kwargs)
        return {
            "sub": "subject-canary-93af",
            "aud": "web-client",
            "email": "email-canary-93af@example.com",
            "email_verified": True,
        }

    monkeypatch.setattr(google_auth, "_get_jwks_client", lambda: FakeJwks())
    monkeypatch.setattr(
        google_auth,
        "get_settings",
        lambda: SimpleNamespace(
            google_audiences=("ios-client", "web-client"),
            debug=True,
            jwt_clock_skew_seconds=60,
        ),
    )
    monkeypatch.setattr(google_auth.jwt, "decode", fake_decode)

    token = "token-canary-header.token-canary-payload.token-canary-signature"
    claims = await google_auth.verify_google_id_token(token)

    assert claims["sub"] == "subject-canary-93af"
    assert seen["audience"] == ["ios-client", "web-client"]
    assert seen["algorithms"] == ["RS256"]
    assert seen["issuer"] == list(google_auth.GOOGLE_ISSUERS)
    assert seen["options"] == {"require": ["exp", "sub", "iss", "aud"]}
    assert seen["leeway"] == 60
    assert "token-canary" not in caplog.text
    assert "subject-canary-93af" not in caplog.text
    assert "email-canary-93af@example.com" not in caplog.text
    assert "web-client" not in caplog.text


@pytest.mark.asyncio
async def test_verify_google_maps_wrong_audience_to_401_without_token_log(monkeypatch, caplog):
    caplog.set_level("INFO")

    class FakeJwks:
        def get_signing_key_from_jwt(self, _token):
            return SimpleNamespace(key=object())

    monkeypatch.setattr(google_auth, "_get_jwks_client", lambda: FakeJwks())
    monkeypatch.setattr(
        google_auth,
        "get_settings",
        lambda: SimpleNamespace(
            google_audiences=("ios-client", "web-client"),
            debug=False,
            jwt_clock_skew_seconds=60,
        ),
    )
    monkeypatch.setattr(
        google_auth.jwt,
        "decode",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(jwt.InvalidAudienceError()),
    )

    with pytest.raises(AuthFailed) as raised:
        await google_auth.verify_google_id_token(
            "failure-token-canary.failure-payload-canary.failure-signature-canary",
        )

    assert raised.value.status_code == 401
    assert raised.value.detail == "Authentication failed"
    assert "failure-token-canary" not in caplog.text
    assert "failure-payload-canary" not in caplog.text


@pytest.mark.asyncio
async def test_verify_google_fails_closed_without_configured_audience(monkeypatch):
    decode_called = False

    class FakeJwks:
        def get_signing_key_from_jwt(self, _token):
            return SimpleNamespace(key=object())

    def fake_decode(*_args, **_kwargs):
        nonlocal decode_called
        decode_called = True
        return {}

    monkeypatch.setattr(google_auth, "_get_jwks_client", lambda: FakeJwks())
    monkeypatch.setattr(
        google_auth,
        "get_settings",
        lambda: SimpleNamespace(google_audiences=(), debug=False),
    )
    monkeypatch.setattr(google_auth.jwt, "decode", fake_decode)

    with pytest.raises(AuthFailed) as raised:
        await google_auth.verify_google_id_token("token")

    assert raised.value.status_code == 401
    assert raised.value.detail == "Authentication failed"
    assert decode_called is False
