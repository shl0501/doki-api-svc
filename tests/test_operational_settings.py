"""운영 설정이 실제로 쓰이는 자리에 닿는지 본다."""

from datetime import timedelta

import pytest
from app.errors import DomainError

from app.config import get_settings
from app.services.payment import worker as payment_worker


@pytest.mark.parametrize(
    ("attempt", "seconds"),
    [(1, 15), (2, 30), (3, 60), (9, 3600), (20, 3600)],
)
def test_payment_backoff_keeps_the_previous_schedule_by_default(attempt, seconds):
    assert payment_worker._backoff(attempt) == timedelta(seconds=seconds)


def test_payment_backoff_follows_the_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "payment_worker_backoff_base_seconds", 2)
    monkeypatch.setattr(settings, "payment_worker_backoff_max_seconds", 10)

    assert [payment_worker._backoff(n).total_seconds() for n in (1, 2, 3, 4)] == [
        2,
        4,
        8,
        10,
    ]


def test_storage_client_is_built_with_bounded_timeouts(monkeypatch):
    import boto3

    from app.clients import build_s3_client

    settings = get_settings()
    monkeypatch.setattr(settings, "aws_s3_bucket", "bucket")
    monkeypatch.setattr(settings, "s3_connect_timeout_seconds", 2.0)
    monkeypatch.setattr(settings, "s3_read_timeout_seconds", 7.0)
    monkeypatch.setattr(settings, "s3_max_attempts", 4)
    seen = {}

    def client(service, **kwargs):
        seen["service"] = service
        seen.update(kwargs)
        return object()

    monkeypatch.setattr(boto3, "client", client)

    build_s3_client(settings)

    assert seen["service"] == "s3"
    assert seen["config"].connect_timeout == 2.0
    assert seen["config"].read_timeout == 7.0
    assert seen["config"].retries == {"max_attempts": 4, "mode": "standard"}


async def _hsts(monkeypatch, **overrides) -> str | None:
    from app.middleware.security_headers import SecurityHeadersMiddleware

    settings = get_settings()
    for name, value in overrides.items():
        monkeypatch.setattr(settings, name, value)
    sent = []

    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})

    async def send(message):
        sent.append(message)

    await SecurityHeadersMiddleware(inner)({"type": "http"}, None, send)
    headers = dict(sent[0]["headers"])
    value = headers.get(b"strict-transport-security")
    return value.decode() if value is not None else None


async def test_hsts_follows_the_settings(monkeypatch):
    assert (
        await _hsts(
            monkeypatch,
            debug=False,
            hsts_max_age_seconds=600,
            hsts_include_subdomains=False,
        )
        == "max-age=600"
    )
    assert (
        await _hsts(
            monkeypatch,
            debug=False,
            hsts_max_age_seconds=600,
            hsts_include_subdomains=True,
        )
        == "max-age=600; includeSubDomains"
    )


async def test_hsts_is_not_sent_in_debug(monkeypatch):
    assert await _hsts(monkeypatch, debug=True) is None


def _token_check(monkeypatch, *, ops: str, chat: str):
    from app.api.routes import internal_capacity

    settings = get_settings()
    monkeypatch.setattr(settings, "internal_ops_token", ops)
    monkeypatch.setattr(settings, "chat_svc_internal_token", chat)
    return internal_capacity._require_ops_token


def test_capacity_accepts_the_chat_token_until_an_ops_token_is_set(monkeypatch):
    check = _token_check(monkeypatch, ops="", chat="chat-token")

    check("chat-token")


def test_capacity_accepts_only_the_ops_token_once_it_is_set(monkeypatch):

    check = _token_check(monkeypatch, ops="ops-token", chat="chat-token")

    check("ops-token")
    for wrong in ("chat-token", "", None):
        with pytest.raises(DomainError) as exc:
            check(wrong)
        assert exc.value.status_code == 401


async def test_platform_restriction_names_the_configured_web_host(db, monkeypatch):
    from app.services import content_access

    monkeypatch.setattr(content_access, "client_is_web", lambda: False)
    settings = get_settings()

    monkeypatch.setattr(settings, "web_base_url", "https://ping.example.com")
    with pytest.raises(content_access.ContentAccessDenied) as exc:
        await content_access.require_audience_access(
            db, audience_rating=content_access.AUDIENCE_ADULT, member_id=None
        )
    assert "웹(ping.example.com)" in str(exc.value.args)

    monkeypatch.setattr(settings, "web_base_url", "")
    with pytest.raises(content_access.ContentAccessDenied) as exc:
        await content_access.require_audience_access(
            db, audience_rating=content_access.AUDIENCE_ADULT, member_id=None
        )
    assert "웹에서만" in str(exc.value.args)
    assert "dokilabs" not in str(exc.value.args)


def test_checkout_page_shows_the_service_name(monkeypatch):
    from app.api.routes import checkout

    assert "__SERVICE_NAME__ 크레딧 충전" in checkout.PAGE
    assert "도키" not in checkout.PAGE
