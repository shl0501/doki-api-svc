"""해외 PayPal 결제를 포트원 없이 PayPal REST(Orders v2)로 직접 받는다.

## 흐름

    prepare   서버가 PayPal 주문을 만든다(금액·통화는 서버가 정한다) → 주문 id 를 웹에 준다
    결제창    웹이 PayPal 버튼에 그 주문 id 를 넘기고 구매자가 승인한다(아직 돈은 안 빠졌다)
    complete  서버가 **capture** 를 부른다 → 이때 돈이 빠진다 → 금액·통화를 대조하고 적립한다

포트원 흐름과 다른 점은 돈이 빠지는 순간을 **서버가 쥔다**는 것이다. 승인 뒤 브라우저가
죽어 complete 가 오지 않으면 capture 도 일어나지 않아 돈이 빠지지 않는다 — "돈은 빠졌는데
크레딧이 없다"가 생기지 않는다. 그래서 웹훅 없이도 안전하다.

## 멱등

capture 에 `PayPal-Request-Id` 를 주문번호로 붙인다. 같은 요청을 다시 보내면 PayPal 이
처음 결과를 그대로 돌려준다. 이미 capture 된 주문(`ORDER_ALREADY_CAPTURED`)은 주문을
다시 조회해 결과를 읽는다. 적립은 `finalize_paid` 가 `PAID` 를 보고 한 번만 한다.

## 금액

`payment.amount` 는 통화의 최소 단위 정수다(`region.py`). PayPal 은 "0.99" 같은 소수
문자열을 받으므로 보낼 때와 대조할 때만 바꾼다.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from urllib.parse import quote

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.models.credit.credit_package import CreditPackage
from app.models.credit.payment import (
    PAYMENT_FAILED,
    PAYMENT_PAID,
    PAYMENT_PREPARE_FAILED,
    PAYMENT_PREPARING,
    PAYMENT_READY,
    Payment,
)
from app.services.payment.complete import PaymentAmountMismatch, PaymentConflict, finalize_paid
from app.services.payment.orders import create_order, get_order
from app.services.payment.prepare import PaymentPrepareConflict
from app.services.payment.region import MINOR_UNIT_EXPONENT

logger = logging.getLogger(__name__)

PROVIDER_PAYPAL = "paypal"

#: 토큰 만료 직전에 쓰다 401 을 받지 않도록 이만큼 일찍 버린다.
_TOKEN_SLACK_SECONDS = 60
_token_cache: dict[tuple[str, str], tuple[str, float]] = {}


class PayPalError(Exception):
    pass


class PayPalNotConfigured(PayPalError):
    """Client ID·Secret 이 없다."""


class PayPalTransportError(PayPalError):
    """통신 실패·5xx. 결과를 모른다 — 다시 물어야 한다."""


class PayPalApiError(PayPalError):
    """4xx. PayPal 이 거절했다. `issue` 는 `details[0].issue`(예: ORDER_ALREADY_CAPTURED)."""

    def __init__(self, status_code: int, name: str, issue: str, payload: dict[str, Any]):
        super().__init__(f"paypal {status_code} {name} {issue}")
        self.status_code = status_code
        self.name = name
        self.issue = issue
        self.payload = payload


def to_paypal_value(minor: int, currency: str) -> str:
    """99 USD(센트) → "0.99", 120 JPY → "120"."""
    exponent = MINOR_UNIT_EXPONENT[currency]
    return f"{Decimal(int(minor)).scaleb(-exponent):.{exponent}f}"


def from_paypal_value(value: str, currency: str) -> int:
    """"0.99" USD → 99. 대조용이라 최소 단위로 딱 떨어지지 않으면 -1 을 낸다."""
    exponent = MINOR_UNIT_EXPONENT.get(currency)
    if exponent is None:
        return -1
    scaled = Decimal(str(value).strip()).scaleb(exponent)
    if scaled != scaled.to_integral_value():
        return -1
    return int(scaled)


class PayPalClient:
    """`httpx.AsyncClient` 를 주입받고 소유하지 않는다(`PortOneClient` 와 같은 규약)."""

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None):
        self._settings = settings
        self._client = client

    @property
    def client_id(self) -> str:
        return self._settings.paypal_client_id.strip()

    async def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        timeout = self._settings.paypal_timeout_seconds
        try:
            if self._client is not None:
                return await self._client.request(method, url, timeout=timeout, **kwargs)
            async with httpx.AsyncClient(timeout=timeout) as client:
                return await client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise PayPalTransportError(f"paypal request failed: {url}: {exc}") from exc

    async def _token(self) -> str:
        if not self._settings.paypal_direct_enabled:
            raise PayPalNotConfigured("PAYPAL_CLIENT_ID/SECRET 이 설정되지 않았다")
        key = (self.client_id, self._settings.paypal_environment)
        cached = _token_cache.get(key)
        if cached and cached[1] > time.monotonic():
            return cached[0]
        response = await self._send(
            "POST",
            f"{self._settings.paypal_api_base}/v1/oauth2/token",
            data={"grant_type": "client_credentials"},
            auth=(self.client_id, self._settings.paypal_client_secret.strip()),
        )
        if response.status_code >= 500:
            raise PayPalTransportError(f"paypal token {response.status_code}")
        if not response.is_success:
            raise PayPalNotConfigured(f"paypal token rejected: {response.status_code}")
        body = response.json()
        token = str(body.get("access_token") or "")
        ttl = int(body.get("expires_in") or 0) - _TOKEN_SLACK_SECONDS
        _token_cache[key] = (token, time.monotonic() + max(ttl, 0))
        return token

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {await self._token()}",
            "Content-Type": "application/json",
            # 응답에 주문·capture 전체를 담게 한다(대조에 필요하다).
            "Prefer": "return=representation",
        }
        if request_id:
            headers["PayPal-Request-Id"] = request_id
        response = await self._send(
            method,
            f"{self._settings.paypal_api_base}{path}",
            json=json_body,
            headers=headers,
        )
        if response.status_code >= 500:
            raise PayPalTransportError(f"paypal {response.status_code} on {path}")
        try:
            payload = response.json()
        except ValueError as exc:
            if response.is_success:
                return {}
            raise PayPalTransportError(f"paypal non-JSON on {path}") from exc
        if not isinstance(payload, dict):
            raise PayPalTransportError(f"paypal non-object on {path}")
        if not response.is_success:
            details = payload.get("details") or [{}]
            issue = str((details[0] or {}).get("issue") or "") if isinstance(details, list) else ""
            raise PayPalApiError(
                response.status_code, str(payload.get("name") or ""), issue, payload
            )
        return payload

    async def create_order(
        self, *, order_no: str, amount: int, currency: str, description: str
    ) -> dict[str, Any]:
        """`POST /v2/checkout/orders` (intent CAPTURE). 금액·통화는 서버가 정한 값이다."""
        return await self._request(
            "POST",
            "/v2/checkout/orders",
            request_id=f"{order_no}:create",
            json_body={
                "intent": "CAPTURE",
                "purchase_units": [
                    {
                        "reference_id": order_no,
                        "custom_id": order_no,
                        "invoice_id": order_no,
                        "description": description[:127],
                        "amount": {
                            "currency_code": currency,
                            "value": to_paypal_value(amount, currency),
                        },
                    }
                ],
                "payment_source": {
                    "paypal": {
                        "experience_context": {
                            # 배송지를 묻지 않는다(디지털 상품).
                            "shipping_preference": "NO_SHIPPING",
                            "user_action": "PAY_NOW",
                        }
                    }
                },
            },
        )

    async def capture_order(self, *, paypal_order_id: str, order_no: str) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/v2/checkout/orders/{quote(paypal_order_id, safe='')}/capture",
            request_id=f"{order_no}:capture",
            json_body={},
        )

    async def get_order(self, *, paypal_order_id: str) -> dict[str, Any]:
        return await self._request(
            "GET", f"/v2/checkout/orders/{quote(paypal_order_id, safe='')}"
        )

    async def refund_capture(self, *, capture_id: str, order_no: str, note: str) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/v2/payments/captures/{quote(capture_id, safe='')}/refund",
            request_id=f"{order_no}:refund",
            json_body={"note_to_payer": note[:255]},
        )


# ── 주문 준비 ─────────────────────────────────────────────────────


async def prepare_paypal_payment(
    db: AsyncSession,
    client: PayPalClient,
    *,
    member_id: int,
    package: CreditPackage,
    idempotency_key: str,
    amount: int,
    currency: str,
    goods_name: str,
    now: datetime | None = None,
) -> Payment:
    """주문 행을 남기고 PayPal 주문을 만든 뒤 READY 를 낸다.

    `prepare_available_at` 을 비워 둔다 — 포트원 사전등록 재시도 worker 가 이 행을
    집어 가지 않게 한다(PayPal 주문은 다시 만들 때 같은 `PayPal-Request-Id` 로 멱등이다).
    """
    now = now or datetime.now(timezone.utc)
    payment = await db.scalar(
        select(Payment).where(
            Payment.member_id == member_id, Payment.idempotency_key == idempotency_key
        )
    )
    if payment is None:
        try:
            payment = await create_order(
                db,
                member_id=member_id,
                package=package,
                status=PAYMENT_PREPARING,
                idempotency_key=idempotency_key,
                amount=amount,
                currency=currency,
                goods_name=goods_name,
                expires_at=now + timedelta(minutes=get_settings().payment_prepare_ttl_minutes),
            )
            payment.provider = PROVIDER_PAYPAL
            await db.commit()
        except IntegrityError:
            await db.rollback()
            payment = await db.scalar(
                select(Payment).where(
                    Payment.member_id == member_id,
                    Payment.idempotency_key == idempotency_key,
                )
            )
            if payment is None:
                raise
    if (
        payment.provider != PROVIDER_PAYPAL
        or payment.credit_package_id != package.id
        or payment.currency != currency
        or int(payment.amount or 0) != int(amount)
    ):
        raise PaymentPrepareConflict("결제 조건이 바뀌었습니다. 새로 요청해 주세요.")
    if payment.status == PAYMENT_READY and payment.provider_payment_id:
        return payment
    if payment.status != PAYMENT_PREPARING:
        raise PaymentPrepareConflict("이미 종료된 결제 준비 요청입니다. 새로 요청해 주세요.")

    order_no = payment.order_no or ""
    await db.commit()
    try:
        created = await client.create_order(
            order_no=order_no,
            amount=int(payment.amount or 0),
            currency=currency,
            description=goods_name,
        )
    except PayPalApiError as exc:
        locked = await get_order(db, order_no, lock=True)
        if locked is not None and locked.status == PAYMENT_PREPARING:
            locked.status = PAYMENT_PREPARE_FAILED
            locked.prepare_last_error_code = (exc.issue or exc.name or "PAYPAL")[:64]
        await db.commit()
        raise

    paypal_order_id = str(created.get("id") or "")
    locked = await get_order(db, order_no, lock=True)
    if locked is None:
        raise PaymentPrepareConflict("주문을 찾을 수 없습니다.")
    if locked.status == PAYMENT_PREPARING:
        locked.status = PAYMENT_READY
        locked.provider_payment_id = paypal_order_id
        locked.prepare_attempt_count += 1
    await db.commit()
    return locked


# ── 확정 ─────────────────────────────────────────────────────────


def _capture(payload: dict[str, Any]) -> dict[str, Any] | None:
    for unit in payload.get("purchase_units") or []:
        captures = ((unit or {}).get("payments") or {}).get("captures") or []
        if captures:
            return captures[0]
    return None


def _custom_id(payload: dict[str, Any]) -> str:
    units = payload.get("purchase_units") or [{}]
    unit = units[0] or {}
    capture = _capture(payload) or {}
    return str(unit.get("custom_id") or capture.get("custom_id") or "")


async def complete_paypal_payment(
    db: AsyncSession,
    client: PayPalClient,
    settings: Settings,
    *,
    order_id: str,
) -> Payment:
    """구매자가 승인한 PayPal 주문을 capture 하고, 대조가 맞으면 적립한다.

    구매자가 승인하지 않았으면(`ORDER_NOT_APPROVED`) 아무것도 바꾸지 않는다 — 버튼을
    닫았을 뿐이다. 카드가 거절되면(`INSTRUMENT_DECLINED`) FAILED 로 적는다.
    """
    payment = await get_order(db, order_id)
    if payment is None or payment.provider != PROVIDER_PAYPAL:
        raise PaymentConflict(f"알 수 없는 주문번호다: {order_id}")
    if payment.status == PAYMENT_PAID:
        await db.commit()
        return payment
    paypal_order_id = payment.provider_payment_id or ""
    if not paypal_order_id:
        raise PaymentConflict("PayPal 주문이 아직 만들어지지 않았다")
    await db.commit()

    try:
        payload = await client.capture_order(paypal_order_id=paypal_order_id, order_no=order_id)
    except PayPalApiError as exc:
        if exc.issue == "ORDER_ALREADY_CAPTURED":
            payload = await client.get_order(paypal_order_id=paypal_order_id)
        elif exc.issue in {"ORDER_NOT_APPROVED", "PAYER_ACTION_REQUIRED"}:
            return payment
        else:
            locked = await get_order(db, order_id, lock=True)
            if locked is not None and locked.status == PAYMENT_READY:
                locked.status = PAYMENT_FAILED
                locked.result_code = (exc.issue or exc.name)[:50] or None
                locked.result_msg = "PayPal 결제가 거절되었습니다."
            await db.commit()
            return locked or payment

    capture = _capture(payload) or {}
    capture_id = str(capture.get("id") or "")
    amount = capture.get("amount") or {}
    currency = str(amount.get("currency_code") or "").upper()
    paid_minor = from_paypal_value(str(amount.get("value") or "0"), currency)

    payment = await get_order(db, order_id, lock=True)
    if payment is None:
        raise PaymentConflict(f"알 수 없는 주문번호다: {order_id}")
    if payment.status == PAYMENT_PAID:
        await db.commit()
        return payment

    if str(capture.get("status") or "") != "COMPLETED":
        # PENDING(판매자 검토 등)은 아직 돈이 확정되지 않았다. 적립하지 않고 둔다.
        payment.result_msg = f"PayPal capture {capture.get('status') or payload.get('status')}"[:255]
        await db.commit()
        return payment

    if (
        currency != (payment.currency or "").upper()
        or paid_minor != int(payment.amount or 0)
        or _custom_id(payload) not in {"", order_id}
    ):
        payment.status = PAYMENT_FAILED
        payment.result_msg = "결제 금액·통화가 주문과 다르다"
        await db.commit()
        await _refund_quietly(client, capture_id=capture_id, order_no=order_id, note="Amount mismatch")
        raise PaymentAmountMismatch(
            f"order={order_id} paid={paid_minor} {currency} "
            f"expected={payment.amount} {payment.currency}"
        )

    # finalize_paid 는 포트원 응답 모양(transactionId·method.type)을 읽는다.
    normalized = dict(payload)
    normalized["transactionId"] = capture_id
    normalized["method"] = {"type": "PayPal"}
    try:
        await finalize_paid(db, payment=payment, payload=normalized, settings=settings)
        await db.commit()
    except Exception:
        await db.rollback()
        await _refund_quietly(client, capture_id=capture_id, order_no=order_id, note="Credit grant failed")
        raise
    return payment


async def _refund_quietly(
    client: PayPalClient, *, capture_id: str, order_no: str, note: str
) -> None:
    """받을 수 없는 돈을 되돌린다. 실패하면 크게 남긴다 — 사람이 환불해야 한다."""
    if not capture_id:
        logger.error("paypal order %s: capture id 없음 — 수동 확인 필요", order_no)
        return
    try:
        await client.refund_capture(capture_id=capture_id, order_no=order_no, note=note)
        logger.warning("paypal order %s 자동 환불했다: %s", order_no, note)
    except PayPalError:
        logger.exception("paypal order %s 환불 실패 — 수동 환불 필요", order_no)
