"""포트원 웹훅 서명 검증 — Standard Webhooks 규격을 손으로 다시 세워 지킨다.

서명 계산을 `webhook_signature.sign` 으로 하지 않고 **여기서 직접 조립한다.**
같은 함수로 만들고 같은 함수로 검증하면, 규격을 잘못 구현해도 테스트는 통과한다.
"""

import base64
import hashlib
import hmac
import time

import pytest

from app.services.payment.portone import webhook_signature
from app.services.payment.portone.errors import PortOneWebhookVerificationError

RAW_SECRET = b"0123456789abcdef0123456789abcdef"
SECRET = "whsec_" + base64.b64encode(RAW_SECRET).decode()
BODY = b'{"type":"Transaction.Paid","data":{"paymentId":"dk_1"}}'


def _sign(webhook_id: str, timestamp: str, body: bytes) -> str:
    """규격 그대로: base64(HMAC-SHA256(secret, "id.timestamp.body"))."""
    digest = hmac.new(
        RAW_SECRET, f"{webhook_id}.{timestamp}.".encode() + body, hashlib.sha256
    ).digest()
    return base64.b64encode(digest).decode()


def _headers(*, webhook_id="msg_1", timestamp=None, signature=None, body=BODY):
    stamp = str(int(time.time())) if timestamp is None else str(timestamp)
    return {
        "webhook-id": webhook_id,
        "webhook-timestamp": stamp,
        "webhook-signature": signature or f"v1,{_sign(webhook_id, stamp, body)}",
    }


def test_valid_signature_passes():
    webhook_signature.verify(SECRET, body=BODY, headers=_headers())


def test_secret_without_prefix_also_works():
    """콘솔에서 `whsec_` 를 빼고 복사해 오는 일이 흔하다."""
    webhook_signature.verify(
        SECRET.removeprefix("whsec_"), body=BODY, headers=_headers()
    )


def test_tampered_body_is_rejected():
    """본문 한 글자만 바뀌어도 서명이 어긋나야 한다."""
    headers = _headers()
    with pytest.raises(PortOneWebhookVerificationError):
        webhook_signature.verify(
            SECRET, body=BODY.replace(b"dk_1", b"dk_2"), headers=headers
        )


def test_signature_from_another_secret_is_rejected():
    other = hmac.new(b"x" * 32, b"whatever", hashlib.sha256).digest()
    headers = _headers(signature="v1," + base64.b64encode(other).decode())
    with pytest.raises(PortOneWebhookVerificationError):
        webhook_signature.verify(SECRET, body=BODY, headers=headers)


def test_signature_over_a_different_webhook_id_is_rejected():
    """헤더의 id 만 바꿔치기해 남의 서명을 재사용하는 길을 막는다."""
    headers = _headers(webhook_id="msg_1")
    headers["webhook-id"] = "msg_2"
    with pytest.raises(PortOneWebhookVerificationError):
        webhook_signature.verify(SECRET, body=BODY, headers=headers)


@pytest.mark.parametrize(
    "missing", ["webhook-id", "webhook-timestamp", "webhook-signature"]
)
def test_missing_header_is_rejected(missing):
    headers = _headers()
    headers.pop(missing)
    with pytest.raises(PortOneWebhookVerificationError):
        webhook_signature.verify(SECRET, body=BODY, headers=headers)


def test_old_timestamp_is_rejected():
    """가로챈 통지를 나중에 다시 밀어 넣는 것(replay)을 막는다."""
    old = int(time.time()) - webhook_signature.WEBHOOK_TOLERANCE_SECONDS - 60
    with pytest.raises(PortOneWebhookVerificationError):
        webhook_signature.verify(SECRET, body=BODY, headers=_headers(timestamp=old))


def test_future_timestamp_is_rejected():
    future = int(time.time()) + webhook_signature.WEBHOOK_TOLERANCE_SECONDS + 60
    with pytest.raises(PortOneWebhookVerificationError):
        webhook_signature.verify(SECRET, body=BODY, headers=_headers(timestamp=future))


def test_multiple_signatures_pass_when_one_matches():
    """시크릿을 교체하는 동안에는 서명이 여럿 온다. 하나만 맞으면 통과다."""
    stamp = str(int(time.time()))
    good = _sign("msg_1", stamp, BODY)
    headers = _headers(
        timestamp=stamp, signature=f"v1,{base64.b64encode(b'nope').decode()} v1,{good}"
    )
    webhook_signature.verify(SECRET, body=BODY, headers=headers)


def test_unknown_signature_version_is_ignored():
    """v2 가 생겨도 v1 만 본다 — 모르는 버전을 통과시키면 안 된다."""
    stamp = str(int(time.time()))
    headers = _headers(timestamp=stamp, signature=f"v2,{_sign('msg_1', stamp, BODY)}")
    with pytest.raises(PortOneWebhookVerificationError):
        webhook_signature.verify(SECRET, body=BODY, headers=headers)


def test_non_base64_secret_is_rejected_loudly():
    """설정을 잘못 넣었으면 조용히 실패하지 말고 알려야 한다."""
    with pytest.raises(PortOneWebhookVerificationError):
        webhook_signature.verify("whsec_not!base64!", body=BODY, headers=_headers())
