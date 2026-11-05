"""포트원 결제 라우트.

돈이 오가는 경로라 "잘 되는 경우"보다 **틀렸을 때 막히는지**를 더 많이 본다:
금액 위변조·서명 위조·중복 수신·결제 후 적립 실패.

포트원 호출은 전부 대역으로 바꾼다. 실제로 부르면 테스트가 외부 서비스에 묶이고,
무엇보다 결제는 되돌릴 수 있는 일이 아니다.

## 나이스페이 때와 달라진 검증의 축

나이스페이 테스트는 "결제창이 보내온 폼의 서명을 우리가 제대로 검증하는가"를 크게
봤다. 포트원에서는 **클라이언트가 보내오는 값을 아예 쓰지 않으므로** 그 축이 사라졌다.
대신 "클라이언트가 뭐라 하든 서버는 포트원에 물어본 값만 쓰는가"를 본다.
"""

import base64
import hashlib
import hmac
import json
import time
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from app.api.routes.payments import get_portone_client
from app.config import get_settings
from app.main import app
from app.models.credit.billing_key import BILLING_KEY_ACTIVE, BillingKey
from app.models.credit.credit_package import CreditPackage
from app.models.credit.payment import (
    PAYMENT_APPROVING,
    PAYMENT_CANCEL_REQUESTED,
    PAYMENT_CANCELLED,
    PAYMENT_FAILED,
    PAYMENT_PAID,
    PAYMENT_PREPARING,
    PAYMENT_READY,
    PAYMENT_VIRTUAL_ACCOUNT_ISSUED,
    Payment,
)
from app.models.credit.credit_history import CreditHistory
from app.models.credit.payment_webhook import PaymentWebhook
from app.models.credit.unprocessed_callback import UnprocessedCallback
from app.models.outbox_event import OUTBOX_PENDING, OutboxEvent
from app.services.member.delete import delete_me
from app.services.payment.outbox import PAYMENT_COMPENSATING_CANCEL
from app.services.payment.worker import PaymentWorker
from app.models.credit.user_credit import UserCredit
from app.models.member.member import Member
from app.models.member.member_identity import MemberIdentity
from app.services.auth import create_access_token
from app.services.credit import get_balance
from app.services.payment.portone.errors import PortOneApiError, PortOneTransportError
from tests.app_settings_seed import delete_app_setting, set_app_setting

STORE_ID = "store-test-0001"
CHANNEL_KEY = "channel-key-inicis"
#: 정기결제는 계약이 따로 돌아 채널이 다르다. 테스트에서도 다른 값으로 둬서
#: 어느 경로가 어느 채널을 쓰는지가 단언에 드러나게 한다.
BILLING_CHANNEL_KEY = "channel-key-inicis-billing"
RAW_WEBHOOK_SECRET = b"0123456789abcdef0123456789abcdef"
WEBHOOK_SECRET = "whsec_" + base64.b64encode(RAW_WEBHOOK_SECRET).decode()


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


def _charge_headers(mid, key="charge-click-1"):
    """빌링키 결제 요청 헤더. 앱은 사용자 동작마다 키를 새로 만들고 재시도에만 같은 키를 쓴다."""
    return {**_auth(mid), "Idempotency-Key": key}


def _paid_payload(*, order_id, amount=3300, transaction_id="tx_1", status=PAYMENT_PAID):
    """포트원 결제 조회 응답. `amount` 가 **객체**인 것이 나이스페이와 다르다."""
    return {
        "id": order_id,
        "transactionId": transaction_id,
        "status": status,
        "orderName": "크레딧 330개",
        "amount": {
            "total": amount,
            "taxFree": 0,
            "vat": 0,
            "supply": amount,
            "discount": 0,
            "paid": amount,
            "cancelled": 0,
            "cancelledTaxFree": 0,
        },
        "currency": "KRW",
        "method": {"type": "PaymentMethodCard", "card": {"name": "신한카드"}},
        "receiptUrl": "https://receipt.portone.io/1",
        "paidAt": "2026-09-09T10:00:00Z",
    }


def _billing_key_payload(billing_key="billing-key-1"):
    return {
        "billingKey": billing_key,
        "storeId": STORE_ID,
        "issuedAt": "2026-09-09T10:00:00Z",
        "methods": [
            {
                "type": "BillingKeyPaymentMethodCard",
                "card": {
                    "publisher": "신한",
                    "issuer": "신한",
                    "name": "신한카드",
                    "number": "123456******1234",
                },
            }
        ],
    }


class StubPortOne:
    """PortOneClient 대역. 부른 기록을 남기고 정해진 응답을 돌려준다."""

    def __init__(self):
        self.store_id = STORE_ID
        self.channel_key = CHANNEL_KEY
        self.billing_channel_key = BILLING_CHANNEL_KEY
        self.calls: list[tuple] = []
        #: paymentId → 조회 응답. 없으면 PAYMENT_NOT_FOUND 로 답한다.
        self.payments: dict[str, dict] = {}
        self.get_payment_error: Exception | None = None
        self.billing_pay_error: Exception | None = None
        #: 결제 호출이 실패로 끝나도 포트원 쪽에 결제 기록이 남는 경우의 그 상태
        #: (응답 유실 뒤 실제로는 결제됨·이미 결제됨·카드사 거절 502).
        self.billing_pay_recorded_status: str | None = None
        self.billing_key_error: Exception | None = None
        #: 포트원 쪽에서 이미 지워진 빌링키의 `deletedAt`.
        self.billing_key_deleted_at: str | None = None
        #: 빌링키 조회 도중에 돌릴 일(같은 키를 다른 요청이 먼저 넣는 경우를 만든다).
        self.during_billing_key_lookup = None
        self.pre_register_error: Exception | None = None

    async def pre_register_payment(self, *, payment_id, total_amount, currency):
        self.calls.append(("pre_register", payment_id, total_amount, currency))
        if self.pre_register_error is not None:
            raise self.pre_register_error
        return {}

    async def get_payment(self, *, payment_id):
        self.calls.append(("get_payment", payment_id))
        if self.get_payment_error is not None:
            raise self.get_payment_error
        payload = self.payments.get(payment_id)
        if payload is None:
            raise PortOneApiError(
                "PAYMENT_NOT_FOUND", "결제 건이 존재하지 않습니다", status_code=404
            )
        return payload

    async def cancel_payment(self, *, payment_id, reason, amount=None):
        self.calls.append(("cancel", payment_id, reason, amount))
        existing = self.payments.get(payment_id) or {}
        total = (existing.get("amount") or {}).get("total", 0)
        return {
            "cancellation": {
                "id": "cancel_1",
                "status": "SUCCEEDED",
                "totalAmount": amount if amount is not None else total,
                "taxFreeAmount": 0,
                "vatAmount": 0,
                "reason": reason,
                "requestedAt": "2026-09-09T11:00:00Z",
                "cancelledAt": "2026-09-09T11:00:00Z",
            }
        }

    async def pay_with_billing_key(
        self,
        *,
        payment_id,
        billing_key,
        order_name,
        amount,
        currency,
        customer_id=None,
        customer_email=None,
    ):
        self.calls.append(("billing_pay", payment_id, billing_key, amount))
        if self.billing_pay_error is not None:
            if self.billing_pay_recorded_status is not None:
                self.payments[payment_id] = _paid_payload(
                    order_id=payment_id,
                    amount=amount,
                    transaction_id="tx_billing",
                    status=self.billing_pay_recorded_status,
                )
            raise self.billing_pay_error
        self.payments[payment_id] = _paid_payload(
            order_id=payment_id, amount=amount, transaction_id="tx_billing"
        )
        return {"payment": {"pgTxId": "pg_1", "paidAt": "2026-09-09T10:00:00Z"}}

    async def get_billing_key_info(self, *, billing_key):
        self.calls.append(("get_billing_key", billing_key))
        if self.billing_key_error is not None:
            raise self.billing_key_error
        if self.during_billing_key_lookup is not None:
            await self.during_billing_key_lookup()
        payload = _billing_key_payload(billing_key)
        if self.billing_key_deleted_at is not None:
            payload["deletedAt"] = self.billing_key_deleted_at
        return payload

    async def delete_billing_key(self, *, billing_key, reason=None):
        self.calls.append(("delete_billing_key", billing_key))
        return {}


@pytest.fixture(autouse=True)
def portone_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "portone_api_secret", "test-secret", raising=False)
    monkeypatch.setattr(settings, "portone_store_id", STORE_ID, raising=False)
    monkeypatch.setattr(settings, "portone_channel_key", CHANNEL_KEY, raising=False)
    monkeypatch.setattr(
        settings, "portone_billing_channel_key", BILLING_CHANNEL_KEY, raising=False
    )
    monkeypatch.setattr(
        settings, "portone_redirect_url", "https://pay.doki.test/done", raising=False
    )
    monkeypatch.setattr(
        settings, "portone_webhook_secret", WEBHOOK_SECRET, raising=False
    )
    return settings


@pytest.fixture
def stub():
    stub = StubPortOne()
    app.dependency_overrides[get_portone_client] = lambda: stub
    yield stub
    app.dependency_overrides.pop(get_portone_client, None)


async def _seed(db, *, price=3300, paid=300, bonus=30, mid=1, email=None):
    db.add(Member(id=mid, status="active", email=email))
    db.add(CreditPackage(id=1, paid_credit=paid, bonus_credit=bonus, price=price))
    await db.flush()


async def _prepare(client, stub, *, mid=1):
    """주문을 하나 만들고 주문번호를 낸다."""
    response = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 1}, headers=_auth(mid)
    )
    assert response.status_code == 200, response.text
    return response.json()["payment_id"]


def _webhook_headers(body: bytes, *, webhook_id="msg_1", timestamp=None, secret=None):
    stamp = str(int(time.time())) if timestamp is None else str(timestamp)
    raw = RAW_WEBHOOK_SECRET if secret is None else secret
    digest = hmac.new(
        raw, f"{webhook_id}.{stamp}.".encode() + body, hashlib.sha256
    ).digest()
    return {
        "webhook-id": webhook_id,
        "webhook-timestamp": stamp,
        "webhook-signature": "v1," + base64.b64encode(digest).decode(),
        "content-type": "application/json",
    }


def _webhook_body(*, order_id, transaction_id="tx_1", event="Transaction.Paid"):
    return json.dumps(
        {
            "type": event,
            "timestamp": "2026-09-09T10:00:01Z",
            "data": {
                "storeId": STORE_ID,
                "paymentId": order_id,
                "transactionId": transaction_id,
            },
        }
    ).encode()


# ── 준비 ──────────────────────────────────────────────────────────


async def test_prepare_creates_ready_order_with_server_side_amount(client, db, stub):
    await _seed(db, price=3300)
    response = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 1}, headers=_auth(1)
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total_amount"] == 3300
    assert body["store_id"] == STORE_ID
    assert body["channel_key"] == CHANNEL_KEY
    assert body["redirect_url"] == "https://pay.doki.test/done"

    payment = await db.scalar(select(Payment).where(Payment.order_no == body["payment_id"]))
    assert payment.status == PAYMENT_READY
    assert int(payment.amount) == 3300


async def test_prepare_locks_the_amount_at_portone(client, db, stub):
    """사전등록을 빼면 결제창이 금액을 고쳐도 돈이 먼저 빠진다."""
    await _seed(db, price=3300)
    order_id = await _prepare(client, stub)
    assert ("pre_register", order_id, 3300, "KRW") in stub.calls


async def test_prepare_idempotency_key_reuses_the_same_ready_order(client, db, stub):
    await _seed(db)
    headers = {**_auth(1), "Idempotency-Key": "checkout-click-1"}
    first = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 1}, headers=headers
    )
    second = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 1}, headers=headers
    )
    assert first.status_code == second.status_code == 200
    assert first.json()["payment_id"] == second.json()["payment_id"]
    assert [call[0] for call in stub.calls].count("pre_register") == 1


async def test_prepare_transport_failure_is_recovered_by_the_same_key(client, db, stub):
    await _seed(db)
    headers = {**_auth(1), "Idempotency-Key": "retry-me"}
    stub.pre_register_error = PortOneTransportError("timeout")
    response = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 1}, headers=headers
    )
    assert response.status_code == 502
    payment = await db.scalar(
        select(Payment).where(Payment.idempotency_key == "retry-me")
    )
    assert payment.status == PAYMENT_PREPARING

    stub.pre_register_error = None
    retried = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 1}, headers=headers
    )
    assert retried.status_code == 200, retried.text
    assert retried.json()["payment_id"] == payment.order_no


async def test_prepare_fails_loudly_when_pre_register_fails(client, db, stub):
    """사전등록이 실패했는데 결제창을 띄우면 금액 보호 없이 결제된다."""
    await _seed(db)
    stub.pre_register_error = PortOneTransportError("boom")
    response = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 1}, headers=_auth(1)
    )
    assert response.status_code == 502


async def test_prepare_requires_auth(client, db, stub):
    await _seed(db)
    response = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 1}
    )
    assert response.status_code in (401, 403)


async def test_prepare_404_for_unknown_package(client, db, stub):
    await _seed(db)
    response = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 999}, headers=_auth(1)
    )
    assert response.status_code == 404


async def test_prepare_sells_offer_package_while_the_offer_is_open(client, db, stub):
    await _seed(db)
    db.add(
        CreditPackage(
            id=101, paid_credit=300, bonus_credit=30, price=2500, offer_code="preregister"
        )
    )
    await db.flush()

    response = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 101}, headers=_auth(1)
    )

    assert response.status_code == 200, response.text
    assert response.json()["total_amount"] == 2500


async def test_prepare_refuses_offer_package_when_the_offer_is_closed(client, db, stub):
    """화면에서 창을 감추는 것만으로는 상품 번호를 아는 요청을 막지 못한다."""
    await _seed(db)
    db.add(
        CreditPackage(
            id=101, paid_credit=300, bonus_credit=30, price=2500, offer_code="preregister"
        )
    )
    await db.flush()
    await set_app_setting(db, "promo.preregister.enabled", "false")

    response = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 101}, headers=_auth(1)
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "OFFER_NOT_AVAILABLE"
    assert await db.scalar(select(Payment.id)) is None
    assert stub.calls == []


# ── 확정 ──────────────────────────────────────────────────────────


async def test_complete_grants_credits(client, db, stub):
    await _seed(db, price=3300, paid=300, bonus=30)
    order_id = await _prepare(client, stub)
    stub.payments[order_id] = _paid_payload(order_id=order_id, amount=3300)

    response = await client.post(
        f"/api/v1/payments/{order_id}/complete", headers=_auth(1)
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == PAYMENT_PAID

    total, paid, free = await get_balance(db, 1)
    assert (paid, free) == (300, 30)
    assert total == 330

    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    assert payment.provider_payment_id == "tx_1"
    assert payment.pay_method == "Card"
    assert payment.receipt_url == "https://receipt.portone.io/1"


async def test_complete_stamps_one_year_expiry_on_purchased_credits(client, db, stub):
    """결제로 산 유상 크레딧은 적립하는 순간 1년 기한이 박힌다.

    충전 화면이 "결제한 시점부터 1년 이내 사용, 미사용분 소멸"이라고 고지한다
    (포인트 충전 업종 입점조건). 원장이 무기한으로 적립하면 화면이 거짓말이 된다.
    """
    from datetime import datetime, timedelta, timezone

    from app.models.credit.credit_lot import CreditLot

    await _seed(db, price=3300, paid=300, bonus=30)
    order_id = await _prepare(client, stub)
    stub.payments[order_id] = _paid_payload(order_id=order_id, amount=3300)

    before = datetime.now(timezone.utc).replace(tzinfo=None)
    response = await client.post(
        f"/api/v1/payments/{order_id}/complete", headers=_auth(1)
    )
    assert response.status_code == 200, response.text

    paid_lot = await db.scalar(select(CreditLot).where(CreditLot.credit_type == "paid"))
    assert paid_lot.expires_at is not None, "유상 크레딧이 무기한으로 적립됐다"
    lifetime = paid_lot.expires_at.replace(tzinfo=None) - before
    assert timedelta(days=365) <= lifetime <= timedelta(days=366, minutes=1)


async def test_complete_commits_receipt_outbox_with_credit_grant(client, db, stub):
    await _seed(db, email="buyer@example.com")
    order_id = await _prepare(client, stub)
    stub.payments[order_id] = _paid_payload(order_id=order_id, amount=3300)

    response = await client.post(
        f"/api/v1/payments/{order_id}/complete", headers=_auth(1)
    )
    assert response.status_code == 200
    event = await db.scalar(select(OutboxEvent))
    assert event is not None
    assert event.status == OUTBOX_PENDING
    assert event.payload["to"] == "buyer@example.com"
    assert event.payload["paymentId"] == order_id


async def test_complete_ignores_what_the_client_claims(client, db, stub):
    """클라이언트가 본문에 무엇을 실어 보내도 서버는 포트원 조회만 본다.

    나이스페이는 결제창이 보낸 폼의 금액을 읽어야 했다. 포트원에서는 읽을 것이
    없으므로, 본문을 붙여 보내도 결과가 달라지지 않아야 한다.
    """
    await _seed(db, price=3300)
    order_id = await _prepare(client, stub)
    stub.payments[order_id] = _paid_payload(order_id=order_id, amount=3300)

    response = await client.post(
        f"/api/v1/payments/{order_id}/complete",
        json={"amount": 100, "status": "PAID"},
        headers=_auth(1),
    )
    assert response.status_code == 200
    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    assert int(payment.amount) == 3300


async def test_complete_cancels_when_paid_amount_differs(client, db, stub, db_session_factory):
    """사전등록이 막고 있어 올 수 없는 길이지만, 와도 받지 않는다."""
    await _seed(db, price=3300)
    order_id = await _prepare(client, stub)
    stub.payments[order_id] = _paid_payload(order_id=order_id, amount=100)

    response = await client.post(
        f"/api/v1/payments/{order_id}/complete", headers=_auth(1)
    )
    assert response.status_code == 400

    # 취소는 요청 안에서 직접 부르지 않는다 — 장부에 "취소 요청됨"을 적고 outbox 에 맡긴다.
    assert not any(c[0] == "cancel" for c in stub.calls)
    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    await db.refresh(payment)
    assert payment.status == PAYMENT_CANCEL_REQUESTED
    event = await db.scalar(
        select(OutboxEvent).where(OutboxEvent.event_type == PAYMENT_COMPENSATING_CANCEL)
    )
    assert event is not None and event.payload["paymentId"] == order_id

    # worker 가 포트원에 취소를 걸고 CANCELLED 로 적는다.
    worker = PaymentWorker(db_session_factory, stub, get_settings(), None)
    assert await worker.run_once() is True
    assert [c for c in stub.calls if c[0] == "cancel"] == [
        ("cancel", order_id, "결제 금액 불일치", None)
    ]
    await db.refresh(payment)
    assert payment.status == PAYMENT_CANCELLED
    assert payment.cancelled_at is not None
    total, _, _ = await get_balance(db, 1)
    assert total == 0


async def test_complete_is_idempotent(client, db, stub):
    """사용자가 새로고침해 두 번 불러도 크레딧은 한 번만 들어간다."""
    await _seed(db, price=3300, paid=300, bonus=30)
    order_id = await _prepare(client, stub)
    stub.payments[order_id] = _paid_payload(order_id=order_id, amount=3300)

    for _ in range(3):
        response = await client.post(
            f"/api/v1/payments/{order_id}/complete", headers=_auth(1)
        )
        assert response.status_code == 200

    total, _, _ = await get_balance(db, 1)
    assert total == 330


async def test_complete_records_failure_when_portone_says_failed(client, db, stub):
    await _seed(db)
    order_id = await _prepare(client, stub)
    stub.payments[order_id] = {
        "id": order_id,
        "transactionId": "tx_1",
        "status": PAYMENT_FAILED,
        "amount": {"total": 3300},
        "failure": {"reason": "카드 한도 초과", "pgCode": "CARD_LIMIT"},
    }

    response = await client.post(
        f"/api/v1/payments/{order_id}/complete", headers=_auth(1)
    )
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == PAYMENT_FAILED
    assert body["result_msg"] == "카드 한도 초과"

    total, _, _ = await get_balance(db, 1)
    assert total == 0


async def test_complete_keeps_order_ready_when_window_was_closed(client, db, stub):
    """결제창을 띄우기만 하고 닫으면 포트원에는 그 건이 없다.

    실패로 적으면 같은 주문으로 다시 시도할 수 없게 된다.
    """
    await _seed(db)
    order_id = await _prepare(client, stub)
    # stub.payments 에 넣지 않는다 → PAYMENT_NOT_FOUND

    response = await client.post(
        f"/api/v1/payments/{order_id}/complete", headers=_auth(1)
    )
    assert response.status_code == 200
    assert response.json()["status"] == PAYMENT_READY


async def test_complete_grants_nothing_for_virtual_account(client, db, stub):
    """가상계좌는 발급만 됐고 아직 입금 전이다. 여기서 주면 공짜가 된다."""
    await _seed(db, price=3300)
    order_id = await _prepare(client, stub)
    payload = _paid_payload(order_id=order_id, amount=3300)
    payload["status"] = PAYMENT_VIRTUAL_ACCOUNT_ISSUED
    stub.payments[order_id] = payload

    response = await client.post(
        f"/api/v1/payments/{order_id}/complete", headers=_auth(1)
    )
    assert response.status_code == 200
    assert response.json()["status"] == PAYMENT_VIRTUAL_ACCOUNT_ISSUED
    total, _, _ = await get_balance(db, 1)
    assert total == 0


async def test_cannot_complete_someone_elses_order(client, db, stub):
    await _seed(db, price=3300)
    db.add(Member(id=2, status="active"))
    await db.flush()
    order_id = await _prepare(client, stub, mid=1)
    stub.payments[order_id] = _paid_payload(order_id=order_id, amount=3300)

    response = await client.post(
        f"/api/v1/payments/{order_id}/complete", headers=_auth(2)
    )
    assert response.status_code == 404
    total, _, _ = await get_balance(db, 1)
    assert total == 0


async def test_complete_502_when_portone_is_unreachable(client, db, stub):
    """결제됐는지 모르는 상태다. 실패로 적지 않는다 — 웹훅이 정리한다."""
    await _seed(db)
    order_id = await _prepare(client, stub)
    stub.get_payment_error = PortOneTransportError("timeout")

    response = await client.post(
        f"/api/v1/payments/{order_id}/complete", headers=_auth(1)
    )
    assert response.status_code == 502
    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    assert payment.status == PAYMENT_READY


# ── 웹훅 ──────────────────────────────────────────────────────────


async def _stuck_order(client, db, stub):
    """결제는 됐는데 `complete` 를 못 부른 주문(앱이 죽었거나 네트워크가 끊겼다)."""
    await _seed(db, price=3300, paid=300, bonus=30)
    order_id = await _prepare(client, stub)
    stub.payments[order_id] = _paid_payload(order_id=order_id, amount=3300)
    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    assert payment.status == PAYMENT_READY
    return order_id


async def test_webhook_rescues_payment_the_client_never_completed(client, db, stub):
    order_id = await _stuck_order(client, db, stub)
    body = _webhook_body(order_id=order_id)

    response = await client.post(
        "/api/v1/payments/portone/webhook", content=body, headers=_webhook_headers(body)
    )
    assert response.status_code == 200

    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    assert payment.status == PAYMENT_PAID
    total, _, _ = await get_balance(db, 1)
    assert total == 330


async def test_webhook_refunds_a_paid_order_whose_member_has_withdrawn(
    client, db, stub, db_session_factory
):
    """결제창을 연 채 탈퇴한 뒤 결제가 확정되면, 받을 회원이 없으므로 적립하지 않고 되돌린다."""
    order_id = await _stuck_order(client, db, stub)
    assert await delete_me(db, 1) is True

    body = _webhook_body(order_id=order_id)
    response = await client.post(
        "/api/v1/payments/portone/webhook", content=body, headers=_webhook_headers(body)
    )
    assert response.status_code == 200

    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    await db.refresh(payment)
    assert payment.status == PAYMENT_CANCEL_REQUESTED
    assert payment.party_id == 1
    granted = await db.scalar(
        select(CreditHistory).where(CreditHistory.reference_type == "payment")
    )
    assert granted is None

    worker = PaymentWorker(db_session_factory, stub, get_settings(), None)
    assert await worker.run_once() is True
    assert [c for c in stub.calls if c[0] == "cancel"] == [
        ("cancel", order_id, "탈퇴한 회원의 결제", None)
    ]
    await db.refresh(payment)
    assert payment.status == PAYMENT_CANCELLED


async def test_webhook_retry_does_not_grant_credits_twice(client, db, stub):
    order_id = await _stuck_order(client, db, stub)
    body = _webhook_body(order_id=order_id)
    headers = _webhook_headers(body)

    for _ in range(3):
        response = await client.post(
            "/api/v1/payments/portone/webhook", content=body, headers=headers
        )
        assert response.status_code == 200

    total, _, _ = await get_balance(db, 1)
    assert total == 330


async def _assert_rejected_without_trace(response, db, order_id):
    """서명을 통과하지 못한 통지는 401 이고, 행도 적립도 남기지 않는다(ADR-0035 X8)."""
    assert response.status_code == 401
    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    assert payment.status == PAYMENT_READY
    total, _, _ = await get_balance(db, 1)
    assert total == 0
    assert (await db.scalars(select(PaymentWebhook))).all() == []


async def test_webhook_with_forged_signature_is_rejected_without_a_row(client, db, stub):
    """서명이 없으면 누구나 "결제 완료"를 밀어 넣을 수 있다. 행도 남기지 않는다 —
    남기면 `transactionId` 만 바꿔 무제한으로 쌓을 수 있다(F01 14번-①)."""
    order_id = await _stuck_order(client, db, stub)
    body = _webhook_body(order_id=order_id)
    headers = _webhook_headers(body, secret=b"x" * 32)

    response = await client.post(
        "/api/v1/payments/portone/webhook", content=body, headers=headers
    )
    await _assert_rejected_without_trace(response, db, order_id)


async def test_webhook_without_signature_headers_is_rejected(client, db, stub):
    order_id = await _stuck_order(client, db, stub)
    body = _webhook_body(order_id=order_id)

    response = await client.post(
        "/api/v1/payments/portone/webhook",
        content=body,
        headers={"content-type": "application/json"},
    )
    await _assert_rejected_without_trace(response, db, order_id)


async def test_replayed_webhook_is_rejected(client, db, stub):
    """가로챈 통지를 한참 뒤에 다시 밀어 넣는 것을 막는다."""
    order_id = await _stuck_order(client, db, stub)
    body = _webhook_body(order_id=order_id)
    headers = _webhook_headers(body, timestamp=int(time.time()) - 3600)

    response = await client.post(
        "/api/v1/payments/portone/webhook", content=body, headers=headers
    )
    await _assert_rejected_without_trace(response, db, order_id)


async def test_webhook_is_closed_when_secret_is_missing(client, db, stub, monkeypatch):
    """시크릿이 없으면 검증할 방법이 없으니 닫는다. 서명이 맞아 보여도 받지 않는다."""
    order_id = await _stuck_order(client, db, stub)
    monkeypatch.setattr(get_settings(), "portone_webhook_secret", "", raising=False)
    body = _webhook_body(order_id=order_id)

    response = await client.post(
        "/api/v1/payments/portone/webhook", content=body, headers=_webhook_headers(body)
    )
    await _assert_rejected_without_trace(response, db, order_id)


async def test_webhook_trusts_the_lookup_not_the_notification(client, db, stub):
    """통지는 Paid 인데 조회는 아니다. 통지만 믿으면 안 준 돈으로 크레딧이 나간다."""
    order_id = await _stuck_order(client, db, stub)
    stub.payments[order_id]["status"] = PAYMENT_FAILED
    body = _webhook_body(order_id=order_id)

    response = await client.post(
        "/api/v1/payments/portone/webhook", content=body, headers=_webhook_headers(body)
    )
    assert response.status_code == 200
    total, _, _ = await get_balance(db, 1)
    assert total == 0
    assert await _unprocessed_codes(db) == ["WEBHOOK_STATUS_MISMATCH"]


async def test_webhook_with_mismatched_amount_grants_nothing(client, db, stub):
    order_id = await _stuck_order(client, db, stub)
    stub.payments[order_id]["amount"]["total"] = 100
    body = _webhook_body(order_id=order_id)

    response = await client.post(
        "/api/v1/payments/portone/webhook", content=body, headers=_webhook_headers(body)
    )
    assert response.status_code == 200
    total, _, _ = await get_balance(db, 1)
    assert total == 0
    assert await _unprocessed_codes(db) == ["WEBHOOK_AMOUNT_MISMATCH"]


async def test_webhook_always_returns_200_even_on_garbage(client, db, stub):
    """식별자를 읽을 수 없는 본문은 다시 받아도 같다 — 200 으로 버린다."""
    body = b"not json at all"
    response = await client.post(
        "/api/v1/payments/portone/webhook", content=body, headers=_webhook_headers(body)
    )
    assert response.status_code == 200


async def _unprocessed_codes(db) -> list[str]:
    rows = await db.scalars(select(UnprocessedCallback).order_by(UnprocessedCallback.id))
    return [row.error_code for row in rows]


async def test_webhook_for_unknown_order_is_kept_as_unprocessed_and_accepted(client, db, stub):
    """다시 받아도 같은 실패는 「처리 못 한 알림」 행 + 200(ADR-0035 X10)."""
    body = _webhook_body(order_id="ord-nobody")
    stub.payments["ord-nobody"] = _paid_payload(order_id="ord-nobody", amount=3300)

    for _ in range(2):
        response = await client.post(
            "/api/v1/payments/portone/webhook", content=body, headers=_webhook_headers(body)
        )
        assert response.status_code == 200

    [row] = list(await db.scalars(select(UnprocessedCallback)))
    assert (row.source, row.error_code, row.event_type) == (
        "portone",
        "WEBHOOK_ORDER_UNKNOWN",
        "Transaction.Paid",
    )
    assert row.payload == body.decode()
    assert row.resolved_at is None


async def test_webhook_lookup_failure_is_5xx_and_the_redelivery_grants(client, db, stub):
    """조회 실패는 다시 받으면 달라질 수 있다 — 5xx 로 재전송을 받고, 재전송이 적립한다."""
    order_id = await _stuck_order(client, db, stub)
    body = _webhook_body(order_id=order_id)
    stub.get_payment_error = PortOneTransportError("timeout")

    first = await client.post(
        "/api/v1/payments/portone/webhook", content=body, headers=_webhook_headers(body)
    )
    assert first.status_code == 502
    total, _, _ = await get_balance(db, 1)
    assert total == 0
    received = await db.scalar(select(PaymentWebhook).where(PaymentWebhook.order_id == order_id))
    assert received.processed_at is None

    stub.get_payment_error = None
    again = await client.post(
        "/api/v1/payments/portone/webhook", content=body, headers=_webhook_headers(body)
    )
    assert again.status_code == 200
    total, _, _ = await get_balance(db, 1)
    assert total == 330
    await db.refresh(received)
    assert received.processed_at is not None and received.applied is True
    assert await _unprocessed_codes(db) == []



# ── 취소 ──────────────────────────────────────────────────────────


async def _paid_order(client, db, stub):
    await _seed(db, price=3300, paid=300, bonus=30)
    order_id = await _prepare(client, stub)
    stub.payments[order_id] = _paid_payload(order_id=order_id, amount=3300)
    response = await client.post(
        f"/api/v1/payments/{order_id}/complete", headers=_auth(1)
    )
    assert response.status_code == 200
    return order_id


async def test_cancel_refunds_and_revokes_credits(client, db, stub):
    order_id = await _paid_order(client, db, stub)

    response = await client.post(
        f"/api/v1/payments/{order_id}/cancel",
        json={"reason": "단순 변심"},
        headers=_auth(1),
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "CANCELLED"

    total, _, _ = await get_balance(db, 1)
    assert total == 0


async def test_cancel_blocked_when_credits_already_spent(client, db, stub):
    """다 쓰고 환불받으면 공짜가 된다 — 회수는 잔액 0 에서 멈추기 때문이다."""
    order_id = await _paid_order(client, db, stub)
    # 330개 중 100개를 썼다고 두면 잔액(230)이 적립분(330)보다 적어진다.
    row = await db.scalar(select(UserCredit).where(UserCredit.party_id == 1))
    row.paid_credit = int(row.paid_credit or 0) - 100
    row.total_credit = int(row.total_credit or 0) - 100
    await db.commit()

    response = await client.post(
        f"/api/v1/payments/{order_id}/cancel",
        json={"reason": "단순 변심"},
        headers=_auth(1),
    )
    assert response.status_code == 409
    assert not any(c[0] == "cancel" for c in stub.calls), "환불을 걸어 버렸다"


async def test_partial_cancel_revokes_only_that_share(client, db, stub):
    order_id = await _paid_order(client, db, stub)

    response = await client.post(
        f"/api/v1/payments/{order_id}/cancel",
        json={"reason": "부분 환불", "cancel_amount": 1100},
        headers=_auth(1),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "PARTIAL_CANCELLED"

    # 1/3 만 환불했으므로 1/3 만 회수한다(내림).
    total, paid, free = await get_balance(db, 1)
    assert paid == 300 - 100
    assert free == 30 - 10


async def test_cannot_cancel_someone_elses_payment(client, db, stub):
    order_id = await _paid_order(client, db, stub)
    db.add(Member(id=2, status="active"))
    await db.commit()

    response = await client.post(
        f"/api/v1/payments/{order_id}/cancel",
        json={"reason": "남의 결제"},
        headers=_auth(2),
    )
    assert response.status_code == 404


async def test_cannot_read_someone_elses_payment(client, db, stub):
    order_id = await _paid_order(client, db, stub)
    db.add(Member(id=2, status="active"))
    await db.commit()

    response = await client.get(f"/api/v1/payments/{order_id}", headers=_auth(2))
    assert response.status_code == 404


async def test_payment_detail_shows_owner_their_order(client, db, stub):
    order_id = await _paid_order(client, db, stub)
    response = await client.get(f"/api/v1/payments/{order_id}", headers=_auth(1))
    assert response.status_code == 200
    assert response.json()["granted_credit"] == 330


# ── 정기결제(빌링) ────────────────────────────────────────────────


async def test_billing_key_registration_never_receives_card_numbers(client, db, stub):
    """서버는 빌링키 문자열만 받는다. 카드번호를 받는 필드가 있으면 안 된다."""
    await _seed(db)
    response = await client.post(
        "/api/v1/payments/billing/keys",
        json={"billing_key": "billing-key-1"},
        headers=_auth(1),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["masked_card_no"] == "123456******1234"
    assert body["card_name"] == "신한카드"


async def test_billing_key_registration_rejects_card_fields(client, db, stub):
    """카드번호를 보내면 스키마가 막는다 — 서버가 PAN 을 만지지 않는다."""
    await _seed(db)
    response = await client.post(
        "/api/v1/payments/billing/keys",
        json={"card_no": "4111111111111111", "exp_year": "30", "exp_month": "12"},
        headers=_auth(1),
    )
    assert response.status_code == 422


async def test_billing_key_from_another_store_is_rejected(client, db, stub):
    """클라이언트가 아무 문자열이나 "내 빌링키"라고 보낼 수 있다."""
    await _seed(db)
    stub.billing_key_error = PortOneApiError(
        "BILLING_KEY_NOT_FOUND", "빌링키가 존재하지 않습니다", status_code=404
    )
    response = await client.post(
        "/api/v1/payments/billing/keys",
        json={"billing_key": "someone-elses-key"},
        headers=_auth(1),
    )
    assert response.status_code == 400


async def test_registering_the_same_billing_key_twice_is_idempotent(client, db, stub):
    """네트워크가 끊겨 앱이 재시도하면 같은 빌링키가 두 번 온다."""
    await _seed(db)
    first = await client.post(
        "/api/v1/payments/billing/keys",
        json={"billing_key": "billing-key-1"},
        headers=_auth(1),
    )
    second = await client.post(
        "/api/v1/payments/billing/keys",
        json={"billing_key": "billing-key-1"},
        headers=_auth(1),
    )
    assert first.json()["id"] == second.json()["id"]

    listed = await client.get("/api/v1/payments/billing/keys", headers=_auth(1))
    assert len(listed.json()["items"]) == 1


async def _register_key(client, mid=1, key="billing-key-1"):
    response = await client.post(
        "/api/v1/payments/billing/keys", json={"billing_key": key}, headers=_auth(mid)
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


# 빌링키 행은 `bid` 하나에 하나다(`uq_billing_key_bid`). 등록은 그 `bid` 로 행을 찾아
# 회원·상태를 보고 정한다. 회원·상태까지 걸어 찾으면 못 찾은 행을 다시 넣다가 500 이 난다.


async def test_reregistering_a_deleted_key_revives_the_same_row(client, db, stub):
    """포트원 삭제가 실패해도 우리 쪽은 지운다. 그 키를 다시 등록하면 같은 행을 되살린다."""
    await _seed(db)
    key_id = await _register_key(client)
    await client.delete(f"/api/v1/payments/billing/keys/{key_id}", headers=_auth(1))

    again = await client.post(
        "/api/v1/payments/billing/keys",
        json={"billing_key": "billing-key-1"},
        headers=_auth(1),
    )
    assert again.status_code == 201, again.text
    assert again.json()["id"] == key_id
    listed = await client.get("/api/v1/payments/billing/keys", headers=_auth(1))
    assert [item["id"] for item in listed.json()["items"]] == [key_id]


async def test_reregistering_a_key_portone_already_deleted_is_refused(client, db, stub):
    """포트원 삭제까지 끝난 키는 되살리지 않는다. 행은 지운 그대로 둔다."""
    await _seed(db)
    key_id = await _register_key(client)
    await client.delete(f"/api/v1/payments/billing/keys/{key_id}", headers=_auth(1))
    stub.billing_key_deleted_at = "2026-11-04T00:00:00Z"

    again = await client.post(
        "/api/v1/payments/billing/keys",
        json={"billing_key": "billing-key-1"},
        headers=_auth(1),
    )
    assert again.status_code == 400, again.text
    listed = await client.get("/api/v1/payments/billing/keys", headers=_auth(1))
    assert listed.json()["items"] == []


async def test_someone_elses_billing_key_string_is_refused(client, db, stub):
    """남이 등록한 키 문자열을 보내면 거절한다. 포트원에 묻기 전에 막는다."""
    await _seed(db)
    db.add(Member(id=2, status="active"))
    await db.flush()
    await _register_key(client, mid=1, key="billing-key-1")
    stub.calls.clear()

    response = await client.post(
        "/api/v1/payments/billing/keys",
        json={"billing_key": "billing-key-1"},
        headers=_auth(2),
    )
    assert response.status_code == 400, response.text
    assert stub.calls == []


@pytest.mark.independent_transactions
async def test_concurrent_registration_of_one_key_returns_the_first_row(
    client, db, stub, db_session_factory
):
    """같은 키 등록 둘이 포트원 조회 동안 겹치면, 늦은 쪽은 먼저 넣은 행을 받는다."""
    await _seed(db)
    await db.commit()

    async def other_request_registers_first():
        async with db_session_factory() as other:
            other.add(BillingKey(member_id=1, bid="billing-key-1", status=BILLING_KEY_ACTIVE))
            await other.commit()

    stub.during_billing_key_lookup = other_request_registers_first
    response = await client.post(
        "/api/v1/payments/billing/keys",
        json={"billing_key": "billing-key-1"},
        headers=_auth(1),
    )
    assert response.status_code == 201, response.text
    async with db_session_factory() as check:
        rows = (await check.scalars(select(BillingKey))).all()
    assert [row.id for row in rows] == [response.json()["id"]]


async def test_billing_charge_grants_credits_without_payment_window(client, db, stub):
    await _seed(db, price=3300, paid=300, bonus=30)
    key_id = await _register_key(client)

    response = await client.post(
        "/api/v1/payments/billing/charge",
        json={"billing_key_id": key_id, "credit_package_id": 1},
        headers=_charge_headers(1),
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == PAYMENT_PAID

    total, _, _ = await get_balance(db, 1)
    assert total == 330


async def test_billing_charge_leaves_approving_when_response_is_lost(client, db, stub):
    """응답을 못 받으면 결제 여부를 **모른다**. 실패로 적으면 돈만 빠진 채 끝난다."""
    await _seed(db, price=3300)
    key_id = await _register_key(client)
    stub.billing_pay_error = PortOneTransportError("timeout")

    response = await client.post(
        "/api/v1/payments/billing/charge",
        json={"billing_key_id": key_id, "credit_package_id": 1},
        headers=_charge_headers(1),
    )
    assert response.status_code == 502

    payment = await db.scalar(
        select(Payment).where(Payment.status == PAYMENT_APPROVING)
    )
    assert payment is not None, "APPROVING 흔적이 없어 웹훅이 구제할 수 없다"


async def test_billing_charge_marks_failed_when_portone_declines(client, db, stub):
    await _seed(db, price=3300)
    key_id = await _register_key(client)
    stub.billing_pay_error = PortOneApiError(
        "PAYMENT_FAILED", "한도 초과", status_code=400
    )

    response = await client.post(
        "/api/v1/payments/billing/charge",
        json={"billing_key_id": key_id, "credit_package_id": 1},
        headers=_charge_headers(1),
    )
    assert response.status_code == 200
    assert response.json()["status"] == PAYMENT_FAILED
    total, _, _ = await get_balance(db, 1)
    assert total == 0


async def test_billing_charge_rejects_someone_elses_key(client, db, stub):
    await _seed(db, price=3300)
    db.add(Member(id=2, status="active"))
    await db.flush()
    key_id = await _register_key(client, mid=1)

    response = await client.post(
        "/api/v1/payments/billing/charge",
        json={"billing_key_id": key_id, "credit_package_id": 1},
        headers=_charge_headers(2),
    )
    assert response.status_code == 404



# ── 빌링키 결제 한 건 = 주문 한 건 (2026-10-29 F02 ④) ─────────────────
#
# 요청마다 새 주문번호(= 포트원 paymentId)를 만들면, 응답을 못 받은 앱의 재시도가
# 포트원에는 다른 결제로 가 두 번 청구된다. 같은 `Idempotency-Key` 는 같은 주문 하나로
# 모이고, 그 주문으로 결제를 거는 것은 처음 요청 한 번뿐이다. 결과를 모르면 조회로 정한다.


async def _charge(client, key_id, *, key="charge-click-1", package=1, mid=1):
    return await client.post(
        "/api/v1/payments/billing/charge",
        json={"billing_key_id": key_id, "credit_package_id": package},
        headers=_charge_headers(mid, key),
    )


def _billing_pays(stub):
    return [c for c in stub.calls if c[0] == "billing_pay"]


async def _expire_charge_lease(db):
    """결제 호출 임대가 끝난 뒤를 만든다(호출 제한 시간이 지나 아무도 결과를 기다리지 않음)."""
    from datetime import datetime, timedelta, timezone

    payment = await db.scalar(select(Payment).where(Payment.status == PAYMENT_APPROVING))
    payment.provider_call_held_until = datetime.now(timezone.utc) - timedelta(seconds=1)
    await db.commit()
    return payment.order_no


async def test_billing_charge_requires_idempotency_key(client, db, stub):
    await _seed(db, price=3300)
    key_id = await _register_key(client)

    response = await client.post(
        "/api/v1/payments/billing/charge",
        json={"billing_key_id": key_id, "credit_package_id": 1},
        headers=_auth(1),
    )
    assert response.status_code == 400
    assert _billing_pays(stub) == [], "키 없이 돈을 긁었다"


async def test_billing_charge_lost_response_is_settled_by_lookup_and_charged_once(
    client, db, stub
):
    """응답은 잃었지만 실제로는 결제됐다. 조회가 확정하고, 같은 키 재시도는 다시 긁지 않는다."""
    await _seed(db, price=3300, paid=300, bonus=30)
    key_id = await _register_key(client)
    stub.billing_pay_error = PortOneTransportError("timeout")
    stub.billing_pay_recorded_status = PAYMENT_PAID

    first = await _charge(client, key_id)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == PAYMENT_PAID

    stub.billing_pay_error = None
    again = await _charge(client, key_id)
    assert again.status_code == 200, again.text
    assert again.json()["status"] == PAYMENT_PAID
    assert again.json()["order_id"] == first.json()["order_id"]
    assert len(_billing_pays(stub)) == 1, "같은 결제를 두 번 긁었다"
    total, _, _ = await get_balance(db, 1)
    assert total == 330


async def test_billing_charge_retry_while_call_is_in_flight_is_refused(client, db, stub):
    """첫 호출의 결과를 아직 모르는 동안 같은 키로 오면 다시 걸지 않고 409 다."""
    await _seed(db, price=3300)
    key_id = await _register_key(client)
    stub.billing_pay_error = PortOneTransportError("timeout")

    first = await _charge(client, key_id)
    assert first.status_code == 502

    stub.billing_pay_error = None
    again = await _charge(client, key_id)
    assert again.status_code == 409
    assert len(_billing_pays(stub)) == 1


async def test_billing_charge_retry_after_lease_settles_by_lookup_without_charging(
    client, db, stub
):
    """조회까지 실패해 결과를 모른 채 끝난 주문. 임대가 끝난 뒤 같은 키로 오면 조회로 정한다."""
    await _seed(db, price=3300, paid=300, bonus=30)
    key_id = await _register_key(client)
    stub.billing_pay_error = PortOneTransportError("timeout")
    stub.get_payment_error = PortOneTransportError("lookup timeout")

    first = await _charge(client, key_id)
    assert first.status_code == 502

    order_id = await _expire_charge_lease(db)
    stub.get_payment_error = None
    stub.billing_pay_error = None
    stub.payments[order_id] = _paid_payload(order_id=order_id, amount=3300)

    again = await _charge(client, key_id)
    assert again.status_code == 200, again.text
    assert again.json()["status"] == PAYMENT_PAID
    assert len(_billing_pays(stub)) == 1
    total, _, _ = await get_balance(db, 1)
    assert total == 330


async def test_billing_charge_never_reached_portone_is_closed_failed_after_lease(
    client, db, stub
):
    """포트원에 결제 기록이 없으면 그 주문은 실패로 닫는다. 다시 결제하려면 새 키다."""
    await _seed(db, price=3300)
    key_id = await _register_key(client)
    stub.billing_pay_error = PortOneTransportError("connect failed")

    first = await _charge(client, key_id)
    assert first.status_code == 502

    await _expire_charge_lease(db)
    stub.billing_pay_error = None
    again = await _charge(client, key_id)
    assert again.status_code == 200, again.text
    assert again.json()["status"] == PAYMENT_FAILED
    assert len(_billing_pays(stub)) == 1

    fresh = await _charge(client, key_id, key="charge-click-2")
    assert fresh.json()["status"] == PAYMENT_PAID
    assert len(_billing_pays(stub)) == 2


async def test_billing_charge_same_key_returns_the_first_failure(client, db, stub):
    """한도 초과로 실패한 뒤 같은 키로 오면 그 결과를 그대로 낸다. 카드를 다시 긁지 않는다."""
    await _seed(db, price=3300)
    key_id = await _register_key(client)
    stub.billing_pay_error = PortOneApiError("PAYMENT_FAILED", "한도 초과", status_code=400)

    first = await _charge(client, key_id)
    assert first.json()["status"] == PAYMENT_FAILED

    stub.billing_pay_error = None
    again = await _charge(client, key_id)
    assert again.status_code == 200
    assert again.json()["status"] == PAYMENT_FAILED
    assert len(_billing_pays(stub)) == 1
    total, _, _ = await get_balance(db, 1)
    assert total == 0


async def test_billing_card_decline_sent_as_502_is_recorded_failed(client, db, stub):
    """포트원은 카드사 거절을 502(`PG_PROVIDER`)로 준다. 조회가 FAILED 면 실패로 끝낸다."""
    await _seed(db, price=3300)
    key_id = await _register_key(client)
    stub.billing_pay_error = PortOneTransportError("portone 502 on /payments/x/billing-key")
    stub.billing_pay_recorded_status = PAYMENT_FAILED

    response = await _charge(client, key_id)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == PAYMENT_FAILED
    payment = await db.scalar(select(Payment))
    await db.refresh(payment)
    assert payment.status == PAYMENT_FAILED


async def test_billing_already_paid_answer_is_confirmed_by_lookup(client, db, stub):
    """4xx 라도 실패로 단정하지 않는다. `ALREADY_PAID` 는 돈이 빠졌다는 뜻이다."""
    await _seed(db, price=3300, paid=300, bonus=30)
    key_id = await _register_key(client)
    stub.billing_pay_error = PortOneApiError("ALREADY_PAID", "이미 결제됨", status_code=409)
    stub.billing_pay_recorded_status = PAYMENT_PAID

    response = await _charge(client, key_id)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == PAYMENT_PAID
    total, _, _ = await get_balance(db, 1)
    assert total == 330


async def test_billing_lookup_rejected_after_pay_is_result_unknown(client, db, stub):
    """결제 호출 뒤 조회가 4xx 면 결과를 모른다(F02 ①). 통신 실패와 같은 502 이고 주문은 APPROVING."""
    await _seed(db, price=3300)
    key_id = await _register_key(client)
    stub.get_payment_error = PortOneApiError("FORBIDDEN", "권한 없음", status_code=403)

    response = await _charge(client, key_id)
    assert response.status_code == 502, response.text
    assert response.json()["detail"] == "결제 결과를 확인하지 못했습니다."
    assert response.json()["code"] == "PAYMENT_RESULT_UNKNOWN"
    payment = await db.scalar(select(Payment))
    await db.refresh(payment)
    assert payment.status == PAYMENT_APPROVING


async def test_complete_lookup_rejected_stays_500(client, db, stub):
    """`/complete` 의 조회 4xx 는 바꾸지 않은 자리다(F01 ⑦) — 500 그대로."""
    await _seed(db)
    order_id = await _prepare(client, stub)
    stub.get_payment_error = PortOneApiError("FORBIDDEN", "권한 없음", status_code=403)

    response = await client.post(f"/api/v1/payments/{order_id}/complete", headers=_auth(1))
    assert response.status_code == 500
    assert response.json()["code"] == "PAYMENT_PROVIDER_REJECTED"


async def test_billing_charge_same_key_for_another_package_conflicts(client, db, stub):
    await _seed(db, price=3300)
    db.add(CreditPackage(id=2, paid_credit=1000, bonus_credit=0, price=9900))
    await db.flush()
    key_id = await _register_key(client)

    first = await _charge(client, key_id)
    assert first.status_code == 200

    other = await _charge(client, key_id, package=2)
    assert other.status_code == 409
    assert len(_billing_pays(stub)) == 1


async def test_billing_charge_refuses_a_key_used_by_checkout(client, db, stub):
    """멱등 키는 결제창 주문과 같은 칸을 쓴다. 결제창 주문에 빌링 결제를 걸지 않는다."""
    await _seed(db, price=3300)
    key_id = await _register_key(client)
    prepared = await client.post(
        "/api/v1/payments/prepare",
        json={"credit_package_id": 1},
        headers=_charge_headers(1, "shared-key"),
    )
    assert prepared.status_code == 200, prepared.text

    response = await _charge(client, key_id, key="shared-key")
    assert response.status_code == 409
    assert _billing_pays(stub) == []


async def test_billing_charge_retry_after_card_removed_still_returns_the_result(
    client, db, stub
):
    """결제 뒤 카드를 지워도 같은 키 재시도는 그 결제의 결과를 받는다(404 가 아니다)."""
    await _seed(db, price=3300)
    key_id = await _register_key(client)
    first = await _charge(client, key_id)
    assert first.json()["status"] == PAYMENT_PAID

    deleted = await client.delete(
        f"/api/v1/payments/billing/keys/{key_id}", headers=_auth(1)
    )
    assert deleted.status_code == 204

    again = await _charge(client, key_id)
    assert again.status_code == 200, again.text
    assert again.json()["status"] == PAYMENT_PAID


async def test_worker_settles_abandoned_billing_charge_by_lookup(
    client, db, stub, db_session_factory
):
    """앱이 다시 오지 않아도 결과를 모르는 주문은 worker 가 조회로 정한다. 다시 긁지 않는다."""
    await _seed(db, price=3300, paid=300, bonus=30)
    key_id = await _register_key(client)
    stub.billing_pay_error = PortOneTransportError("timeout")
    stub.get_payment_error = PortOneTransportError("lookup timeout")
    assert (await _charge(client, key_id)).status_code == 502

    order_id = await _expire_charge_lease(db)
    stub.get_payment_error = None
    stub.payments[order_id] = _paid_payload(order_id=order_id, amount=3300)

    worker = PaymentWorker(db_session_factory, stub, get_settings(), None)
    assert await worker.run_once() is True

    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    await db.refresh(payment)
    assert payment.status == PAYMENT_PAID
    assert len(_billing_pays(stub)) == 1
    total, _, _ = await get_balance(db, 1)
    assert total == 330


async def test_worker_closes_billing_charge_portone_never_saw(
    client, db, stub, db_session_factory
):
    await _seed(db, price=3300)
    key_id = await _register_key(client)
    stub.billing_pay_error = PortOneTransportError("connect failed")
    assert (await _charge(client, key_id)).status_code == 502

    order_id = await _expire_charge_lease(db)
    worker = PaymentWorker(db_session_factory, stub, get_settings(), None)
    assert await worker.run_once() is True

    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    await db.refresh(payment)
    assert payment.status == PAYMENT_FAILED
    assert len(_billing_pays(stub)) == 1


async def test_billing_is_closed_outside_allowed_countries(client, db, stub):
    """일단 국내만 연다(2026-10-28). 해외는 PayPal 단건으로 산다."""
    await _seed(db)
    key_id = await _register_key(client)
    stub.calls.clear()
    overseas = {"CloudFront-Viewer-Country": "US"}

    registered = await client.post(
        "/api/v1/payments/billing/keys",
        json={"billing_key": "billing-key-2"},
        headers={**_auth(1), **overseas},
    )
    charged = await client.post(
        "/api/v1/payments/billing/charge",
        json={"billing_key_id": key_id, "credit_package_id": 1},
        headers={**_charge_headers(1), **overseas},
    )
    assert registered.status_code == charged.status_code == 503
    assert registered.json()["detail"]["code"] == "PAYMENT_METHOD_UNAVAILABLE"
    assert charged.json()["detail"]["code"] == "PAYMENT_METHOD_UNAVAILABLE"
    assert stub.calls == []


async def test_billing_countries_are_a_policy_value(client, db, stub):
    """나라를 늘릴 때 코드를 고치지 않는다 — 정책 값만 바꾼다."""
    await _seed(db)
    await set_app_setting(db, "payment.billing.allowed_countries", "KR,US")
    response = await client.post(
        "/api/v1/payments/billing/keys",
        json={"billing_key": "billing-key-1"},
        headers={**_auth(1), "CloudFront-Viewer-Country": "US"},
    )
    assert response.status_code == 201, response.text


async def test_billing_is_closed_when_allowed_countries_is_missing(client, db, stub):
    """정책 행이 없으면 국내에서도 닫는다 — 어느 나라에 열지 모르는 채로 카드를 긁지 않는다."""
    await _seed(db)
    await delete_app_setting(db, "payment.billing.allowed_countries")
    response = await client.post(
        "/api/v1/payments/billing/keys",
        json={"billing_key": "billing-key-1"},
        headers=_auth(1),
    )
    assert response.status_code == 503
    assert stub.calls == []


async def test_billing_keys_list_only_shows_own_active_keys(client, db, stub):
    await _seed(db)
    db.add(Member(id=2, status="active"))
    await db.flush()
    await _register_key(client, mid=1, key="key-mine")
    await _register_key(client, mid=2, key="key-theirs")

    response = await client.get("/api/v1/payments/billing/keys", headers=_auth(1))
    assert len(response.json()["items"]) == 1


async def test_deleted_billing_key_disappears_from_list(client, db, stub):
    await _seed(db)
    key_id = await _register_key(client)

    deleted = await client.delete(
        f"/api/v1/payments/billing/keys/{key_id}", headers=_auth(1)
    )
    assert deleted.status_code == 204
    assert ("delete_billing_key", "billing-key-1") in stub.calls

    response = await client.get("/api/v1/payments/billing/keys", headers=_auth(1))
    assert response.json()["items"] == []


async def test_billing_routes_are_not_shadowed_by_order_id_route(client, db, stub):
    """`/{order_id}` 를 먼저 선언하면 "billing" 이 주문번호로 잡혀 여기가 404 가 된다."""
    await _seed(db)
    response = await client.get("/api/v1/payments/billing/keys", headers=_auth(1))
    assert response.status_code == 200
    assert "items" in response.json()


async def test_webhook_route_is_not_shadowed_by_order_id_route(client, db, stub):
    """`/portone/webhook` 도 마찬가지다 — 주문번호로 잡히면 포트원이 404 를 받는다."""
    body = b"{}"
    response = await client.post(
        "/api/v1/payments/portone/webhook", content=body, headers=_webhook_headers(body)
    )
    assert response.status_code == 200


# ── 정기결제만 아직 계약이 안 된 구간 ────────────────────────────
#
# 일반결제와 정기결제는 계약이 따로 돈다(카드사 심사가 더 붙는다). 그래서 "단건은
# 되는데 정기는 아직" 인 구간이 실제로 생긴다. 그 구간에서 단건이 함께 막히면
# 매출을 통째로 못 여는 것이고, 정기가 조용히 열려 있으면 결제창이 거절한다.


@pytest.fixture
def billing_not_contracted(monkeypatch, stub):
    """정기결제 계약이 아직인 상태.

    대역은 설정을 읽지 않고 값을 들고 있으므로 함께 비운다 — 실제 클라이언트는
    `settings.portone_billing_channel_key` 를 그때그때 읽는다.
    """
    monkeypatch.setattr(
        get_settings(), "portone_billing_channel_key", "", raising=False
    )
    stub.billing_channel_key = ""


async def test_one_time_payment_still_opens(client, db, stub, billing_not_contracted):
    """정기결제가 닫혀도 단건은 열려 있어야 한다 — 이게 이 분리의 요점이다."""
    await _seed(db)
    response = await client.post(
        "/api/v1/payments/prepare",
        json={"credit_package_id": 1},
        headers=_auth(1),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["channel_key"] == CHANNEL_KEY
    assert body["billing_channel_key"] is None, "닫혔는데 채널을 내려보냈다"


async def test_billing_key_registration_is_closed(
    client, db, stub, billing_not_contracted
):
    await _seed(db)
    response = await client.post(
        "/api/v1/payments/billing/keys",
        json={"billing_key": "billing-key-1"},
        headers=_auth(1),
    )
    assert response.status_code == 503
    assert not any(c[0] == "billing_key_info" for c in stub.calls)


async def test_billing_charge_is_closed(client, db, stub, billing_not_contracted):
    await _seed(db)
    response = await client.post(
        "/api/v1/payments/billing/charge",
        json={"credit_package_id": 1, "billing_key_id": 1},
        headers=_charge_headers(1),
    )
    assert response.status_code == 503
    assert not any(c[0] == "billing_pay" for c in stub.calls), "돈을 긁어 버렸다"


async def test_listing_and_deleting_cards_stay_open(
    client, db, stub, billing_not_contracted
):
    """정기결제를 닫아도 **이미 등록한 카드를 빼는 길**은 막지 않는다."""
    await _seed(db)
    listed = await client.get("/api/v1/payments/billing/keys", headers=_auth(1))
    assert listed.status_code == 200

    removed = await client.delete("/api/v1/payments/billing/keys/999", headers=_auth(1))
    assert removed.status_code != 503


async def test_prepare_hands_down_the_billing_channel_when_contracted(client, db, stub):
    await _seed(db)
    response = await client.post(
        "/api/v1/payments/prepare",
        json={"credit_package_id": 1},
        headers=_auth(1),
    )
    body = response.json()
    assert body["channel_key"] == CHANNEL_KEY
    assert body["billing_channel_key"] == BILLING_CHANNEL_KEY
    assert body["channel_key"] != body["billing_channel_key"], "둘이 갈리는지가 핵심이다"


# ── 성인인증 게이트 ───────────────────────────────────────────────
# PAYMENT_ADULT_REQUIRED 가 켜지면 결제 진입점(prepare·billing/charge)은
# 본인인증(KCP)을 마친 성인만 통과시킨다. 근거는 서버가 저장한 member_identity
# 뿐이다 — 클라이언트가 뭐라고 주장해도 읽지 않는다.


@pytest.fixture
def adult_gate(portone_settings, monkeypatch):
    monkeypatch.setattr(portone_settings, "payment_adult_required", True, raising=False)
    monkeypatch.setattr(
        portone_settings,
        "portone_identity_channel_key",
        "channel-kcp-identity",
        raising=False,
    )
    return portone_settings


async def _verify_identity(db, *, mid=1, birth_year=1995):
    db.add(
        MemberIdentity(
            member_id=mid,
            identity_verification_id=f"iv-{mid}",
            birth_date=date(birth_year, 6, 15),
            verified_at=datetime.now(timezone.utc),
        )
    )
    await db.flush()


async def test_prepare_blocks_unverified_member_when_gate_is_on(
    client, db, stub, adult_gate
):
    await _seed(db)
    response = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 1}, headers=_auth(1)
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"
    assert stub.calls == [], "막았으면 포트원에 사전등록도 하면 안 된다"


async def test_prepare_blocks_verified_minor(client, db, stub, adult_gate):
    """인증을 했어도 연 나이 미성년이면 결제할 수 없다. 코드도 다르다 —

    IDENTITY_VERIFICATION_REQUIRED 를 주면 클라이언트가 인증 화면으로 보내는데,
    미성년에게는 그게 출구가 아니다.
    """
    await _seed(db)
    await _verify_identity(db, birth_year=date.today().year - 18)  # 연 나이 18
    response = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 1}, headers=_auth(1)
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "ADULT_REQUIRED"


async def test_prepare_passes_verified_adult(client, db, stub, adult_gate):
    """연 나이 19(그해 1월 1일을 맞은 사람)는 생일 전이어도 성인이다."""
    await _seed(db)
    await _verify_identity(db, birth_year=date.today().year - 19)
    response = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 1}, headers=_auth(1)
    )
    assert response.status_code == 200, response.text


async def test_billing_charge_blocks_unverified_member_when_gate_is_on(
    client, db, stub, adult_gate
):
    await _seed(db)
    response = await client.post(
        "/api/v1/payments/billing/charge",
        json={"credit_package_id": 1, "billing_key_id": 1},
        headers=_charge_headers(1),
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"
    assert not any(c[0] == "billing_pay" for c in stub.calls), "돈을 긁어 버렸다"


async def _age_payment(db, order_id, *, days, seconds=0):
    from datetime import datetime, timedelta, timezone

    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    payment.approved_at = datetime.now(timezone.utc) - timedelta(days=days, seconds=seconds)
    await db.commit()


async def test_self_cancel_is_allowed_inside_the_window(client, db, stub):
    order_id = await _paid_order(client, db, stub)
    await _age_payment(db, order_id, days=6)

    response = await client.post(
        f"/api/v1/payments/{order_id}/cancel",
        json={"reason": "단순 변심"},
        headers=_auth(1),
    )

    assert response.status_code == 200, response.text


async def test_self_cancel_is_refused_after_the_window(client, db, stub):
    """기간이 지난 결제는 고객센터(관리자 취소)를 거친다."""
    order_id = await _paid_order(client, db, stub)
    await _age_payment(db, order_id, days=7, seconds=60)

    response = await client.post(
        f"/api/v1/payments/{order_id}/cancel",
        json={"reason": "단순 변심"},
        headers=_auth(1),
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "SELF_CANCEL_WINDOW_EXPIRED"
    assert response.json()["detail"]["cancel_days"] == 7
    assert not any(c[0] == "cancel" for c in stub.calls), "환불을 걸어 버렸다"
    total, _, _ = await get_balance(db, 1)
    assert total == 330


async def test_self_cancel_window_follows_the_database_row(client, db, stub):
    from tests.app_settings_seed import set_app_setting

    order_id = await _paid_order(client, db, stub)
    await _age_payment(db, order_id, days=10)
    await set_app_setting(db, "payment.self_cancel_days", "14")
    await db.commit()

    response = await client.post(
        f"/api/v1/payments/{order_id}/cancel",
        json={"reason": "단순 변심"},
        headers=_auth(1),
    )

    assert response.status_code == 200, response.text


async def test_bonus_credit_expiry_follows_the_database_row(client, db, stub):
    from datetime import timedelta

    from app.models.credit.credit_lot import CreditLot
    from tests.app_settings_seed import set_app_setting

    await _seed(db, price=3300, paid=300, bonus=30)
    await set_app_setting(db, "credit.bonus_expire_days", "30")
    await db.commit()
    order_id = await _prepare(client, stub)
    stub.payments[order_id] = _paid_payload(order_id=order_id, amount=3300)

    response = await client.post(
        f"/api/v1/payments/{order_id}/complete", headers=_auth(1)
    )

    assert response.status_code == 200, response.text
    # 유상 lot 에도 기한(1년)이 붙으므로 무상 lot 만 본다.
    lots = (await db.scalars(select(CreditLot).where(CreditLot.credit_type == "free"))).all()
    expiring = [lot for lot in lots if lot.expires_at is not None]
    assert len(expiring) == 1, "보너스 크레딧에 만료일이 붙지 않았다"
    expires_at = expiring[0].expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    remaining = expires_at - datetime.now(timezone.utc)
    assert timedelta(days=29) < remaining <= timedelta(days=30)


# ── 만료 설정을 못 읽으면 결제를 열지 않는다 (2026-10-30 F01 ⑨·F02 ⑥) ─────────
#
# 결제로 산 크레딧은 적립하는 순간 `credit.paid_expire_months`·`credit.bonus_expire_days`
# 로 기한을 박는다. 행이 없거나 값이 틀리면 적립할 수 없으니, 돈이 움직이기 전에 주문을
# 열지 않는다. 연 뒤에 행이 사라졌으면 결제를 되돌리고 같은 코드로 답한다(500 이 아니다).

BROKEN_EXPIRY = [
    ("credit.paid_expire_months", None),
    ("credit.bonus_expire_days", "-1"),
]


async def _break_setting(db, key, bad):
    from tests.app_settings_seed import delete_app_setting

    if bad is None:
        await delete_app_setting(db, key)
    else:
        await set_app_setting(db, key, bad)


def _grant_unavailable(response):
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "CREDIT_GRANT_UNAVAILABLE"


@pytest.mark.parametrize(("key", "bad"), BROKEN_EXPIRY)
async def test_prepare_refuses_when_credit_expiry_is_unavailable(client, db, stub, key, bad):
    await _seed(db)
    await _break_setting(db, key, bad)

    response = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 1}, headers=_auth(1)
    )

    _grant_unavailable(response)
    assert await db.scalar(select(Payment)) is None
    assert not [c for c in stub.calls if c[0] == "pre_register"]


@pytest.mark.parametrize(("key", "bad"), BROKEN_EXPIRY)
async def test_complete_refunds_with_code_when_credit_expiry_vanished_after_prepare(
    client, db, stub, key, bad
):
    """결제창을 연 뒤 행이 사라졌다. 돈은 되돌리고, 앱은 500 대신 이유가 담긴 503 을 받는다."""
    await _seed(db, price=3300, paid=300, bonus=30)
    order_id = await _prepare(client, stub)
    stub.payments[order_id] = _paid_payload(order_id=order_id, amount=3300)
    await _break_setting(db, key, bad)

    response = await client.post(f"/api/v1/payments/{order_id}/complete", headers=_auth(1))

    _grant_unavailable(response)
    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    await db.refresh(payment)
    assert payment.status == PAYMENT_CANCEL_REQUESTED
    event = await db.scalar(
        select(OutboxEvent).where(OutboxEvent.event_type == PAYMENT_COMPENSATING_CANCEL)
    )
    assert event is not None and event.payload["paymentId"] == order_id
    total, _, _ = await get_balance(db, 1)
    assert total == 0


@pytest.mark.parametrize(("key", "bad"), BROKEN_EXPIRY)
async def test_billing_charge_refuses_before_charging_when_credit_expiry_is_unavailable(
    client, db, stub, key, bad
):
    await _seed(db, price=3300)
    key_id = await _register_key(client)
    await _break_setting(db, key, bad)

    response = await _charge(client, key_id)

    _grant_unavailable(response)
    assert _billing_pays(stub) == [], "적립할 수 없는데 카드를 긁었다"
    assert await db.scalar(select(Payment)) is None
