"""Google Play 구매 조회(`purchases.products.get`)와 RTDN(Pub/Sub push) 해석.

앱이 준 구매 토큰을 믿지 않고 Play Developer API 로 **직접 묻는다**(포트원 결제와 같은
원칙). 서비스 계정 키로 OAuth 토큰을 받는 데만 google-auth 를 쓰고, API 호출은 httpx 다.

## 서버는 소비(consume)·확인(acknowledge)을 하지 않는다

클라이언트가 우리 서버의 성공 응답을 받은 **뒤에** `consumeAsync` 한다. 서버가 먼저
소비하면 응답이 유실됐을 때 앱은 "끝나지 않은 구매"를 다시 보낼 근거를 잃는다. 소비하면
확인도 함께 된다. 3일 안에 확인되지 않은 구매는 구글이 자동 환불한다 — 그래서 앱은
미완료 구매를 실행할 때마다 다시 보내야 한다(우리 쪽은 멱등이라 안전하다).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import logging
import threading
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from app.services.payment.iap.catalog import PLATFORM_ANDROID
from app.services.payment.iap.errors import (
    IapError,
    IapInvalidPurchase,
    IapNotConfigured,
    IapPurchasePending,
    IapPurchaseRevoked,
    IapStoreUnavailable,
)
from app.services.payment.iap.grant import PROVIDER_GOOGLE, StorePurchase, google_token_key

logger = logging.getLogger(__name__)

API_BASE = "https://androidpublisher.googleapis.com/androidpublisher/v3"
SCOPE = "https://www.googleapis.com/auth/androidpublisher"

#: `purchaseState`
PURCHASED = 0
CANCELLED = 1
PENDING = 2
#: `purchaseType` 0 = 라이선스 테스터의 테스트 구매(돈이 들지 않는다). 없으면 실제 구매.
PURCHASE_TYPE_TEST = 0


def account_id_for(member_id: int) -> str:
    """AND 가 결제창에 싣는 `obfuscatedAccountId`(`PlayBillingManager.kt`)와 같은 값.

    회원 id 를 그대로 보내지 않고 해시한다. Play 조회 응답의 `obfuscatedExternalAccountId`
    로 돌아오므로 지급을 요청한 회원과 대조한다. 인증 수단으로 쓰지 않는다.
    """
    return hashlib.sha256(f"doki-member:{member_id}".encode()).hexdigest()


def load_service_account_info(encoded: str) -> dict[str, Any]:
    """`GOOGLE_PLAY_SERVICE_ACCOUNT_JSON` 은 키 JSON 파일의 base64 한 줄이다."""
    try:
        info = json.loads(base64.b64decode(encoded.strip(), validate=True))
    except (binascii.Error, ValueError) as exc:
        raise IapNotConfigured("GOOGLE_PLAY_SERVICE_ACCOUNT_JSON 이 base64 JSON 이 아니다") from exc
    if not isinstance(info, dict) or info.get("type") != "service_account":
        raise IapNotConfigured("GOOGLE_PLAY_SERVICE_ACCOUNT_JSON 이 서비스 계정 키가 아니다")
    return info


class _TokenSource:
    """서비스 계정 액세스 토큰. 만료 전까지 재사용하고 갱신은 스레드에서 한다."""

    def __init__(self, info: dict[str, Any]) -> None:
        from google.oauth2 import service_account

        self._credentials = service_account.Credentials.from_service_account_info(
            info, scopes=[SCOPE]
        )
        self._lock = threading.Lock()

    def _refresh(self) -> str:
        import google.auth.transport.requests

        with self._lock:
            if not self._credentials.valid:
                self._credentials.refresh(google.auth.transport.requests.Request())
            return self._credentials.token

    async def token(self) -> str:
        if self._credentials.valid:
            return self._credentials.token
        try:
            return await asyncio.to_thread(self._refresh)
        except Exception as exc:  # google.auth.exceptions.* · requests 오류
            logger.exception("google play service account token refresh failed")
            raise IapStoreUnavailable("구글 결제 서버와 통신하지 못했습니다.") from exc


_token_sources: dict[str, _TokenSource] = {}


def token_source_for(encoded: str) -> _TokenSource:
    key = hashlib.sha256(encoded.encode()).hexdigest()
    source = _token_sources.get(key)
    if source is None:
        source = _TokenSource(load_service_account_info(encoded))
        _token_sources[key] = source
    return source


class GooglePlayClient:
    def __init__(
        self,
        *,
        package_name: str,
        token_source: Any,
        http: httpx.AsyncClient | None = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.package_name = package_name
        self._token_source = token_source
        self._http = http
        self._timeout = timeout_seconds

    async def get_product_purchase(self, product_id: str, purchase_token: str) -> dict[str, Any]:
        url = (
            f"{API_BASE}/applications/{quote(self.package_name, safe='')}"
            f"/purchases/products/{quote(product_id, safe='')}"
            f"/tokens/{quote(purchase_token, safe='')}"
        )
        headers = {"Authorization": f"Bearer {await self._token_source.token()}"}
        try:
            if self._http is not None:
                response = await self._http.get(url, headers=headers, timeout=self._timeout)
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as http:
                    response = await http.get(url, headers=headers)
        except httpx.HTTPError as exc:
            raise IapStoreUnavailable("구글 결제 서버와 통신하지 못했습니다.") from exc

        if response.status_code in (400, 404, 410):
            raise IapInvalidPurchase("구글 결제 정보를 확인하지 못했습니다.")
        if response.status_code in (401, 403):
            # 서비스 계정 권한(Play Console > 사용자 및 권한) 문제다. 사용자 잘못이 아니다.
            logger.error(
                "google play API refused service account status=%s body=%s",
                response.status_code,
                response.text[:500],
            )
            raise IapStoreUnavailable("구글 결제 서버와 통신하지 못했습니다.")
        if response.status_code >= 400:
            raise IapStoreUnavailable("구글 결제 서버와 통신하지 못했습니다.")
        try:
            body = response.json()
        except ValueError as exc:
            raise IapStoreUnavailable("구글 결제 서버의 응답을 읽지 못했습니다.") from exc
        if not isinstance(body, dict):
            raise IapStoreUnavailable("구글 결제 서버의 응답을 읽지 못했습니다.")
        return body


def purchase_from_response(
    *, product_id: str, purchase_token: str, body: dict[str, Any]
) -> StorePurchase:
    """조회 결과로 지급할 수 있는지 가린다. 결제 완료(0)만 받는다."""
    state = body.get("purchaseState")
    if state == PENDING:
        raise IapPurchasePending("결제가 아직 끝나지 않았습니다.")
    if state == CANCELLED:
        raise IapPurchaseRevoked("취소된 구매입니다.")
    if state != PURCHASED:
        raise IapInvalidPurchase("구글 결제 상태를 알 수 없습니다.")
    test = body.get("purchaseType") == PURCHASE_TYPE_TEST
    return StorePurchase(
        provider=PROVIDER_GOOGLE,
        platform=PLATFORM_ANDROID,
        transaction_key=google_token_key(purchase_token),
        product_id=product_id,
        environment="Test" if test else "Production",
        order_id=body.get("orderId"),
        quantity=int(body.get("quantity") or 1),
        raw={**body, "productId": product_id, "purchaseToken": purchase_token},
    )


#: 영구 거절(위조·만료 토큰, 취소된 구매)을 기억하는 시간. 앱은 소비하지 못한 토큰을 실행할
#: 때마다 다시 보낸다 — 그때마다 Play API 를 부르지 않는다. 프로세스 메모리라 재시작하면 잊는다.
REJECTION_TTL_SECONDS = 600.0
_REJECTION_LIMIT = 10_000
_rejections: dict[str, tuple[float, IapError]] = {}


def remembered_rejection(token_key: str) -> IapError | None:
    entry = _rejections.get(token_key)
    if entry is None:
        return None
    if time.monotonic() - entry[0] >= REJECTION_TTL_SECONDS:
        _rejections.pop(token_key, None)
        return None
    return entry[1]


def remember_rejection(token_key: str, exc: IapError) -> None:
    """다시 물어도 결과가 같은 거절만 기억한다. 보류·통신 실패는 기억하지 않는다."""
    if not isinstance(exc, (IapInvalidPurchase, IapPurchaseRevoked)):
        return
    if len(_rejections) >= _REJECTION_LIMIT:
        _rejections.clear()
    _rejections[token_key] = (time.monotonic(), exc)


def forget_rejections() -> None:
    _rejections.clear()


@dataclass(frozen=True)
class VoidedPurchase:
    package_name: str
    purchase_token: str
    order_id: str | None


def parse_rtdn(envelope: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Pub/Sub push 본문 → (packageName, DeveloperNotification). 모양이 틀리면 ValueError."""
    message = envelope.get("message")
    if not isinstance(message, dict) or not message.get("data"):
        raise ValueError("no message.data")
    notification = json.loads(base64.b64decode(message["data"]))
    if not isinstance(notification, dict):
        raise ValueError("notification is not an object")
    return str(notification.get("packageName") or ""), notification


def voided_purchase(notification: dict[str, Any]) -> VoidedPurchase | None:
    voided = notification.get("voidedPurchaseNotification")
    if not isinstance(voided, dict) or not voided.get("purchaseToken"):
        return None
    return VoidedPurchase(
        package_name=str(notification.get("packageName") or ""),
        purchase_token=str(voided["purchaseToken"]),
        order_id=voided.get("orderId"),
    )
