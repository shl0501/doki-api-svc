"""인증 설정이 실제 검증 경로에 닿는지 본다."""

from datetime import datetime, timedelta, timezone

import jwt
import pytest
from app.services.auth.errors import AuthFailed
from sqlalchemy import select

from app.config import get_settings
from app.models.member.auth_session import AuthSession
from app.models.member.member import Member
from app.services.auth import apple_auth, kakao_auth
from app.services.auth.jwt_tokens import create_access_token, decode_access_token
from app.services.auth.refresh_tokens import issue_session


def test_access_token_carries_the_configured_issuer(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "jwt_issuer", "ping")
    monkeypatch.setattr(settings, "app_name", "whatever-the-app-is-called")

    token = create_access_token(7)

    claims = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"], issuer="ping")
    assert claims["iss"] == "ping"
    assert decode_access_token(token)["sub"] == "7"


def test_token_from_another_issuer_is_rejected(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "jwt_issuer", "dokilabs-backend")
    old_token = create_access_token(7)

    monkeypatch.setattr(settings, "jwt_issuer", "ping")

    with pytest.raises(AuthFailed) as exc:
        decode_access_token(old_token)
    assert exc.value.status_code == 401


async def test_refresh_session_lives_for_the_configured_days(db, monkeypatch):
    monkeypatch.setattr(get_settings(), "jwt_refresh_ttl_days", 30)
    db.add(Member(id=1, status="active"))
    await db.flush()

    await issue_session(db, member_id=1)

    session = await db.scalar(select(AuthSession))
    expires_at = session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    remaining = expires_at - datetime.now(timezone.utc)
    assert timedelta(days=29) < remaining <= timedelta(days=30)


class _Key:
    key = "signing-key"


class _Jwks:
    def get_signing_key_from_jwt(self, token):
        return _Key()


@pytest.fixture
def apple_claims(monkeypatch):
    """서명 검증을 걷어 내고 claims 와 decode 인자만 본다."""
    seen = {}
    claims = {"sub": "apple-user", "iss": apple_auth.APPLE_ISSUER, "aud": "com.example.web"}

    def decode(token, key, **kwargs):
        seen.update(kwargs)
        return dict(claims)

    monkeypatch.setattr(apple_auth, "_get_jwks_client", lambda: _Jwks())
    monkeypatch.setattr(apple_auth.jwt, "decode", decode)
    monkeypatch.setattr(apple_auth, "jwt_payload_preview", lambda token: {})
    return claims, seen


async def test_apple_accepts_any_configured_audience(monkeypatch, apple_claims):
    _, seen = apple_claims
    settings = get_settings()
    monkeypatch.setattr(settings, "apple_bundle_id", "com.example.app,com.example.web")
    monkeypatch.setattr(settings, "jwt_clock_skew_seconds", 45)

    claims = await apple_auth.verify_apple_id_token("x" * 20)

    assert claims["sub"] == "apple-user"
    assert seen["leeway"] == 45


async def test_apple_rejects_an_audience_outside_the_list(monkeypatch, apple_claims):
    monkeypatch.setattr(get_settings(), "apple_bundle_id", "com.example.app")

    with pytest.raises(AuthFailed) as exc:
        await apple_auth.verify_apple_id_token("x" * 20)
    assert exc.value.status_code == 401


async def test_apple_rejects_everything_when_no_audience_is_configured(
    monkeypatch, apple_claims
):
    monkeypatch.setattr(get_settings(), "apple_bundle_id", "")

    with pytest.raises(AuthFailed) as exc:
        await apple_auth.verify_apple_id_token("x" * 20)
    assert exc.value.status_code == 401


async def test_kakao_refuses_a_redirect_uri_outside_the_allow_list(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "kakao_rest_api_key", "rest-key")
    monkeypatch.setattr(
        settings, "kakao_allowed_redirect_uris", "https://app.example.com/auth/kakao"
    )

    def no_network(*args, **kwargs):
        raise AssertionError("카카오를 부르기 전에 거절해야 한다")

    monkeypatch.setattr(kakao_auth.httpx, "AsyncClient", no_network)

    with pytest.raises(AuthFailed) as exc:
        await kakao_auth.exchange_kakao_authorization_code(
            "code", "https://evil.example.com/steal"
        )
    assert exc.value.status_code == 401
