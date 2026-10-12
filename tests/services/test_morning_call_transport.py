from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.config import get_settings
from app.services.member import push_send
from app.services.morning_call.transport import FCMSender


async def invoke(
    monkeypatch, status=200, body=None, headers=None, expires=None, **extra
):
    requests = []

    async def token(creds):
        return "test-access"

    def handle(request):
        import json

        requests.append(json.loads(request.content))
        return httpx.Response(
            status,
            json=body if body is not None else {"name": "projects/test/messages/1"},
            headers=headers,
        )

    client_type = httpx.AsyncClient
    monkeypatch.setattr(push_send, "_credentials", lambda: (object(), "test"))
    monkeypatch.setattr(push_send, "_access_token", token)
    monkeypatch.setattr(
        "app.services.morning_call.transport.httpx.AsyncClient",
        lambda **kwargs: client_type(transport=httpx.MockTransport(handle), **kwargs),
    )
    sender = FCMSender(get_settings())
    result = await sender.send(
        token="device-token",
        title="유나",
        body="일어날 시간이야",
        data={"occurrence_id": "10"},
        expires_at=expires or datetime.now(timezone.utc) + timedelta(seconds=90),
        **extra,
    )
    await sender.aclose()
    return result, requests


async def test_fcm_expiration_and_deduplication_identity(monkeypatch):
    result, requests = await invoke(monkeypatch)
    assert result.accepted
    message = requests[0]["message"]
    assert "notification" not in message
    assert "notification" not in message["android"]
    assert message["apns"]["payload"]["aps"]["alert"]["title"] == "유나"
    assert 0 < int(message["android"]["ttl"][:-1]) <= 90
    assert message["apns"]["payload"]["aps"]["category"] == "MORNING_CALL"
    assert message["apns"]["headers"]["apns-push-type"] == "alert"
    assert message["apns"]["headers"]["apns-collapse-id"] == "morning-call-10"
    assert (
        int(message["apns"]["headers"]["apns-expiration"])
        > datetime.now(timezone.utc).timestamp()
    )


@pytest.mark.parametrize(
    "status,body,invalid,retryable",
    [
        (
            404,
            {
                "error": {
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.firebase.fcm.v1.FcmError",
                            "errorCode": "UNREGISTERED",
                        }
                    ]
                }
            },
            True,
            False,
        ),
        (404, {"error": {"status": "NOT_FOUND"}}, False, False),
        (403, {"error": {"status": "PERMISSION_DENIED"}}, False, True),
        (400, {"error": {"status": "INVALID_ARGUMENT"}}, False, False),
        (500, [], False, True),
        (200, {}, False, True),
    ],
)
async def test_only_specific_unregistered_error_invalidates_device(
    monkeypatch, status, body, invalid, retryable
):
    result, _ = await invoke(monkeypatch, status, body)
    assert not result.accepted
    assert result.invalid_token is invalid
    assert result.retryable is retryable


@pytest.mark.parametrize(
    "status,header,expected", [(429, None, 60), (503, "80", 80), (429, "100", 100)]
)
async def test_provider_retry_after_is_respected(monkeypatch, status, header, expected):
    result, _ = await invoke(
        monkeypatch, status, {}, {"Retry-After": header} if header else {}
    )
    assert result.retry_after_seconds == expected


async def test_expired_notification_never_contacts_fcm(monkeypatch):
    result, requests = await invoke(
        monkeypatch, expires=datetime.now(timezone.utc) - timedelta(seconds=1)
    )
    assert result.code == "EXPIRED"
    assert requests == []


async def test_missing_credentials_cannot_be_reported_as_success(monkeypatch):
    monkeypatch.setattr(push_send, "_credentials", lambda: None)
    result = await FCMSender(get_settings()).send(
        token="test",
        title="test",
        body="test",
        data={},
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=90),
    )
    assert not result.accepted
    assert result.code == "FCM_NOT_CONFIGURED"
