"""포트원 웹훅 서명 검증 — Standard Webhooks 규격.

나이스페이는 본문 안에 `signature` 필드를 넣어 보냈다. 포트원은 **헤더**로 보낸다.

    webhook-id          이 통지의 고유 id. 재전송해도 같다
    webhook-timestamp   유닉스 초. 오래된 통지를 되쓰는 것(replay)을 막는다
    webhook-signature   "v1,<base64> v1,<base64> ..." — 시크릿 교체 중에는 둘이 온다

서명 대상은 `{webhook-id}.{webhook-timestamp}.{본문 원문}` 이고 HMAC-SHA256 이다.

## 본문을 반드시 원문 그대로 써야 한다

`await request.json()` 으로 파싱한 뒤 다시 `json.dumps` 하면 공백·키 순서·유니코드
이스케이프가 달라져 **서명이 100% 어긋난다**. 라우트에서 `await request.body()` 로
받은 바이트를 그대로 넘긴다.

## 시크릿은 base64 다

`whsec_` 접두사를 떼고 base64 로 디코드한 **바이트**가 HMAC 키다. 문자열을 그대로
키로 쓰면 언제나 실패한다.

규격 출처: https://www.standardwebhooks.com/ , 포트원 서버 SDK 의 `webhook.verify`.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import time
from collections.abc import Mapping

from app.services.payment.portone.errors import PortOneWebhookVerificationError

#: 이 시간(초)보다 오래되었거나 미래인 통지는 거부한다. 포트원 SDK 와 같은 값이다.
WEBHOOK_TOLERANCE_SECONDS = 5 * 60

_SECRET_PREFIX = "whsec_"


def _raw_secret(secret: str) -> bytes:
    value = secret.strip()
    if value.startswith(_SECRET_PREFIX):
        value = value[len(_SECRET_PREFIX) :]
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise PortOneWebhookVerificationError(
            "PORTONE_WEBHOOK_SECRET 이 base64 가 아니다"
        ) from exc
    if not raw:
        raise PortOneWebhookVerificationError("PORTONE_WEBHOOK_SECRET 이 비어 있다")
    return raw


def _check_timestamp(raw: str, *, now: int | None = None) -> None:
    current = int(time.time()) if now is None else now
    try:
        sent = int(raw)
    except ValueError as exc:
        raise PortOneWebhookVerificationError("webhook-timestamp 가 숫자가 아니다") from exc
    if current - sent > WEBHOOK_TOLERANCE_SECONDS:
        raise PortOneWebhookVerificationError("webhook-timestamp 가 너무 오래되었다")
    if sent - current > WEBHOOK_TOLERANCE_SECONDS:
        raise PortOneWebhookVerificationError("webhook-timestamp 가 미래다")


def sign(secret: str, *, webhook_id: str, timestamp: str, body: bytes) -> bytes:
    """검증과 테스트가 함께 쓰는 서명 계산. 여기가 규격의 유일한 출처다."""
    to_sign = b"%s.%s.%s" % (webhook_id.encode(), timestamp.encode(), body)
    return hmac.digest(_raw_secret(secret), to_sign, "sha256")


def verify(secret: str, *, body: bytes, headers: Mapping[str, str]) -> None:
    """검증에 실패하면 예외를 던진다. 통과하면 조용히 돌아온다.

    `headers` 는 대소문자를 가리지 않는 매핑이어야 한다(Starlette 의 `request.headers`
    가 그렇다).
    """
    webhook_id = headers.get("webhook-id")
    timestamp = headers.get("webhook-timestamp")
    signature_header = headers.get("webhook-signature")
    if not webhook_id or not timestamp or not signature_header:
        raise PortOneWebhookVerificationError("웹훅 서명 헤더가 없다")

    _check_timestamp(timestamp)

    expected = sign(secret, webhook_id=webhook_id, timestamp=timestamp, body=body)

    # 시크릿을 교체하는 동안에는 서명이 여럿 온다. 하나만 맞으면 통과다.
    for versioned in signature_header.split(" "):
        version, _, encoded = versioned.partition(",")
        if version != "v1" or not encoded:
            continue
        try:
            candidate = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            continue
        if hmac.compare_digest(candidate, expected):
            return
    raise PortOneWebhookVerificationError("맞는 웹훅 서명이 없다")
