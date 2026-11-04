"""Google Play 구매 조회(`purchases.products.get`)·주문 조회(`orders.get`)와 RTDN(Pub/Sub push) 해석.

앱이 준 구매 토큰을 믿지 않고 Play Developer API 로 **직접 묻는다**(포트원 결제와 같은
원칙). 서비스 계정 키로 OAuth 토큰을 받는 데만 google-auth 를 쓰고, API 호출은 httpx 다.

## 소모성 크레딧은 앱이 소비(consume)한다

클라이언트가 우리 서버의 성공 응답을 받은 **뒤에** `consumeAsync` 한다. 서버가 먼저
소비하면 응답이 유실됐을 때 앱은 "끝나지 않은 구매"를 다시 보낼 근거를 잃는다. 소비하면
확인도 함께 된다. 3일 안에 확인되지 않은 구매는 구글이 자동 환불한다 — 그래서 앱은
미완료 구매를 실행할 때마다 다시 보내야 한다(우리 쪽은 멱등이라 안전하다).

구독(SUBS)은 소비하지 않는다. 서버가 `subscriptionsv2.get`과 `orders.get`으로 확인하고
주문별 지급을 커밋한 뒤 `subscriptions.acknowledge`한다. 확인 실패는 재시도하며 중복 지급하지 않는다.

## 금액은 주문 조회로 받는다

`purchases.products.get` 에는 가격이 없다. 구매 응답의 `orderId` 로 `orders.get` 을 불러
`total`(할인·세금 반영 뒤 구매자가 낸 금액)을 `payment.amount`·`currency` 로 적는다.
주문 조회가 실패해도 지급은 막지 않는다 — 금액은 기록이고, 구매 검증은 이미 끝났다.
그 경우 금액을 비워 두고 error 로그를 남긴다.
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
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Any
from urllib.parse import quote, urlencode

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

    def _app_url(self, path: str) -> str:
        return f"{API_BASE}/applications/{quote(self.package_name, safe='')}{path}"

    async def _get(self, url: str, *, operation: str = "purchase_get") -> httpx.Response:
        headers = {"Authorization": f"Bearer {await self._token_source.token()}"}
        try:
            if self._http is not None:
                response = await self._http.get(url, headers=headers, timeout=self._timeout)
            else:
                async with httpx.AsyncClient(timeout=self._timeout) as http:
                    response = await http.get(url, headers=headers)
        except httpx.HTTPError as exc:
            logger.warning("google play request failed operation=%s transport=%s", operation, type(exc).__name__)
            raise IapStoreUnavailable("구글 결제 서버와 통신하지 못했습니다.") from exc
        if response.status_code >= 400:
            # 구매 토큰이 든 URL과 Google 응답 본문은 남기지 않는다.
            logger.warning("google play request failed operation=%s status=%s", operation, response.status_code)
        if response.status_code in (401, 403):
            # 서비스 계정 권한(Play Console > 사용자 및 권한) 문제다. 사용자 잘못이 아니다.
            raise IapStoreUnavailable("구글 결제 서버와 통신하지 못했습니다.")
        return response

    async def get_product_purchase(self, product_id: str, purchase_token: str) -> dict[str, Any]:
        response = await self._get(
            self._app_url(
                f"/purchases/products/{quote(product_id, safe='')}"
                f"/tokens/{quote(purchase_token, safe='')}"
            )
        )
        if response.status_code in (400, 404, 410):
            raise IapInvalidPurchase("구글 결제 정보를 확인하지 못했습니다.")
        return _json_body(response)

    async def get_order(self, order_id: str) -> dict[str, Any]:
        """`orders.get`. 구매 조회가 통과한 뒤에 부르므로 어떤 실패든 통신 실패로 본다."""
        return _json_body(await self._get(self._app_url(f"/orders/{quote(order_id, safe='')}"), operation="order_get"))

    async def get_subscription(self, purchase_token: str) -> dict[str, Any]:
        response = await self._get(self._app_url(
            f"/purchases/subscriptionsv2/tokens/{quote(purchase_token, safe='')}"
        ), operation="subscription_get")
        if response.status_code in (400, 404, 410):
            raise IapInvalidPurchase("구독 정보를 확인하지 못했습니다.")
        return _json_body(response)

    async def list_voided_purchases(self, *, start_time: datetime) -> list[dict[str, Any]]:
        """`voidedpurchases.list`(type=1: 단품·구독). 잃은 환불 RTDN 을 대조가 다시 찾는 원장이다.

        Google 은 최근 30일 안의 `start_time` 만 받는다. 수량 기반 부분 환불은 포함하지 않는다(기본값).
        """
        items: list[dict[str, Any]] = []
        page: str | None = None
        while True:
            params = {"type": "1", "startTime": str(int(start_time.timestamp() * 1000)), "maxResults": "1000"}
            if page:
                params["token"] = page
            body = _json_body(await self._get(
                self._app_url("/purchases/voidedpurchases") + "?" + urlencode(params), operation="voided_list"))
            items.extend(item for item in body.get("voidedPurchases") or [] if isinstance(item, dict))
            page = (body.get("tokenPagination") or {}).get("nextPageToken")
            if not page:
                return items

    async def acknowledge_subscription(self, product_id: str, purchase_token: str) -> None:
        """앱·RTDN 경합/응답 유실은 Google의 확인 상태로 복구한다. 미확인은 실패로 남긴다."""
        url = self._app_url(
            f"/purchases/subscriptions/{quote(product_id, safe='')}/tokens/"
            f"{quote(purchase_token, safe='')}:acknowledge"
        )
        headers = {"Authorization": f"Bearer {await self._token_source.token()}"}
        try:
            # 외부 요청마다 timeout을 새로 시작해 무한히 늘어나지 않도록 전체 복구도 제한한다.
            async with asyncio.timeout(self._timeout * 2):
                for attempt in range(2):
                    status = None
                    try:
                        if self._http is not None:
                            response = await self._http.post(url, headers=headers, json={}, timeout=self._timeout)
                        else:
                            async with httpx.AsyncClient(timeout=self._timeout) as http:
                                response = await http.post(url, headers=headers, json={})
                        status = response.status_code
                        if 200 <= status < 300:
                            return
                    except httpx.HTTPError as exc:
                        logger.warning("google play request failed operation=subscription_ack transport=%s", type(exc).__name__)
                    logger.warning("google play request failed operation=subscription_ack status=%s attempt=%s", status, attempt + 1)
                    # 다른 요청이 먼저 확인했거나 성공 응답만 유실됐을 수 있다. 오류를 무조건 삼키지 않는다.
                    try:
                        current = await self.get_subscription(purchase_token)
                    except IapError:
                        current = {}
                    if current.get("acknowledgementState") == "ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED":
                        logger.info("google play subscription acknowledgement recovered by readback")
                        return
                    if attempt == 1 or status not in {None, 409, 429, 500, 502, 503, 504}:
                        break
                    await asyncio.sleep(0.25)
        except TimeoutError as exc:
            logger.warning("google play acknowledgement recovery deadline exceeded")
            raise IapStoreUnavailable("구독 확인을 완료하지 못했습니다. 다시 시도해 주세요.") from exc
        raise IapStoreUnavailable("구독 확인을 완료하지 못했습니다. 다시 시도해 주세요.")


def _json_body(response: httpx.Response) -> dict[str, Any]:
    if response.status_code >= 400:
        raise IapStoreUnavailable("구글 결제 서버와 통신하지 못했습니다.")
    try:
        body = response.json()
    except ValueError as exc:
        raise IapStoreUnavailable("구글 결제 서버의 응답을 읽지 못했습니다.") from exc
    if not isinstance(body, dict):
        raise IapStoreUnavailable("구글 결제 서버의 응답을 읽지 못했습니다.")
    return body


def price_from_order(order: dict[str, Any] | None) -> tuple[str | None, Decimal | None]:
    """주문의 `total`(google.type.Money: `currencyCode`·`units`·`nanos`) → (통화, 금액)."""
    total = (order or {}).get("total")
    if not isinstance(total, dict) or not total.get("currencyCode"):
        return None, None
    nanos = Decimal(int(total.get("nanos") or 0)) / Decimal(10**9)
    return str(total["currencyCode"]), Decimal(str(total.get("units") or 0)) + nanos


def purchase_with_order(purchase: StorePurchase, order: dict[str, Any]) -> StorePurchase:
    """`orders.get` 응답으로 금액·통화를 채우고 원문을 `raw["order"]` 에 남긴다."""
    currency, amount = price_from_order(order)
    return replace(purchase, currency=currency, amount=amount, raw={**purchase.raw, "order": order})


async def attach_order(client: GooglePlayClient, purchase: StorePurchase) -> StorePurchase:
    """주문을 조회해 붙인다. 실패하면 금액 없이 그대로 돌려준다(지급은 막지 않는다)."""
    if not purchase.order_id:
        logger.error("google play purchase has no orderId token=%s", purchase.transaction_key)
        return purchase
    try:
        order = await client.get_order(purchase.order_id)
    except IapError:
        logger.error(
            "google play order lookup failed; amount left empty order=%s", purchase.order_id
        )
        return purchase
    return purchase_with_order(purchase, order)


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
