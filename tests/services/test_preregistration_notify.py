import httpx
import pytest

from app.services import preregistration_notify
from app.services.preregistration_notify import (
    build_message,
    mask_contact,
    notify_preregistration,
)


@pytest.mark.parametrize(
    ("contact", "masked"),
    [
        ("someone@example.com", "so*****@ex*****.com"),
        ("ab@x.io", "a*@x*.io"),
        ("010-1234-5678", "*******5678"),
        ("01012345678", "*******5678"),
        ("카톡아이디doki", "카톡******"),
    ],
)
def test_contact_is_masked_before_it_leaves(contact, masked):
    assert mask_contact(contact) == masked


def test_message_never_carries_the_full_contact():
    message = build_message(
        registration_id=12, contact="someone@example.com", marketing_agreed=True, total=12
    )

    assert "someone@example.com" not in message
    assert "#12" in message
    assert "누적 신청: 12명" in message
    assert "동의" in message


class _Client:
    sent: list[tuple[str, dict]] = []
    status = 204
    error: Exception | None = None

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json):
        if _Client.error is not None:
            raise _Client.error
        _Client.sent.append((url, json))
        return httpx.Response(_Client.status)


@pytest.fixture
def client(monkeypatch):
    _Client.sent = []
    _Client.status = 204
    _Client.error = None
    monkeypatch.setattr(preregistration_notify.httpx, "AsyncClient", _Client)
    return _Client


async def _notify(url):
    return await notify_preregistration(
        url, registration_id=3, contact="010-1234-5678", marketing_agreed=False, total=3
    )


async def test_discord_gets_content_and_slack_gets_text(client):
    assert await _notify("https://discord.com/api/webhooks/1/abc") is True
    assert await _notify("https://hooks.slack.com/services/T/B/x") is True

    assert list(client.sent[0][1]) == ["content"]
    assert list(client.sent[1][1]) == ["text"]
    assert "5678" in client.sent[0][1]["content"]
    assert "1234" not in client.sent[0][1]["content"]


async def test_no_address_means_no_call(client):
    assert await _notify("   ") is False
    assert client.sent == []


async def test_a_dead_channel_does_not_raise(client):
    client.error = httpx.ConnectTimeout("timed out")
    assert await _notify("https://discord.com/api/webhooks/1/abc") is False

    client.error = None
    client.status = 404
    assert await _notify("https://discord.com/api/webhooks/1/abc") is False


@pytest.mark.parametrize(
    ("raw", "normalized"),
    [
        ("010-1234-5678", "01012345678"),
        ("01012345678", "01012345678"),
        ("+82 10-1234-5678", "01012345678"),
        ("011 123 4567", "0111234567"),
        ("02-123-4567", None),
        ("mail@example.com", None),
        ("", None),
    ],
)
def test_phone_normalization(raw, normalized):
    from app.services.preregistration_bonus import normalize_phone

    assert normalize_phone(raw) == normalized
