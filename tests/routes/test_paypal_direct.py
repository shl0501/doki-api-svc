"""해외 PayPal 직접 연동(포트원 없이 PayPal REST Orders v2).

보려는 것:

- 키가 있으면 해외 prepare 가 포트원 사전등록 대신 PayPal 주문을 만든다(금액은 서버가 정한다).
- complete 는 서버가 capture 하고, 금액·통화가 주문과 같을 때만 적립한다(한 번만).
- 구매자가 승인하지 않았으면 아무것도 바꾸지 않는다. 금액이 다르면 환불하고 400.
- 국내(KR)는 그대로 포트원이다.
"""

import httpx
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models.credit.payment import (
    PAYMENT_CANCEL_REQUESTED,
    PAYMENT_CANCELLED,
    PAYMENT_FAILED,
    PAYMENT_PAID,
    PAYMENT_READY,
    Payment,
)
from app.services.credit import get_balance
from app.services.payment import paypal as paypal_module
from app.services.payment.paypal import PayPalApiError, from_paypal_value, to_paypal_value
from app.services.payment.worker import PaymentWorker
from tests.routes.test_overseas_payments import (  # noqa: F401 — 픽스처를 끌어온다
    _from,
    _prepare,
    _seed,
    paypal_channel,
)
from tests.routes.test_payments_api import (  # noqa: F401
    CHANNEL_KEY,
    _auth,
    adult_gate,
    portone_settings,
    stub,
)


class FakePayPal:
    def __init__(self):
        self.calls: list[tuple] = []
        self.capture_result: dict | Exception | None = None

    async def create_order(self, *, order_no, amount, currency, description):
        self.calls.append(("create", order_no, amount, currency))
        return {"id": f"PP-{order_no}", "status": "CREATED"}

    async def capture_order(self, *, paypal_order_id, order_no):
        self.calls.append(("capture", paypal_order_id, order_no))
        if isinstance(self.capture_result, Exception):
            raise self.capture_result
        return self.capture_result

    async def get_order(self, *, paypal_order_id):
        self.calls.append(("get", paypal_order_id))
        return self.capture_result if isinstance(self.capture_result, dict) else {}

    async def refund_capture(self, *, capture_id, order_no, note):
        self.calls.append(("refund", capture_id, order_no))
        return {"status": "COMPLETED"}


def _captured(order_no: str, value: str, currency: str, status: str = "COMPLETED") -> dict:
    return {
        "id": f"PP-{order_no}",
        "status": "COMPLETED",
        "purchase_units": [
            {
                "custom_id": order_no,
                "payments": {
                    "captures": [
                        {
                            "id": "CAP-1",
                            "status": status,
                            "amount": {"currency_code": currency, "value": value},
                        }
                    ]
                },
            }
        ],
    }


@pytest.fixture(autouse=True)
def fake_paypal(paypal_channel, monkeypatch):
    monkeypatch.setattr(paypal_channel, "paypal_client_id", "client-id-public", raising=False)
    monkeypatch.setattr(paypal_channel, "paypal_client_secret", "secret", raising=False)
    fake = FakePayPal()
    for name in ("create_order", "capture_order", "get_order", "refund_capture"):
        monkeypatch.setattr(paypal_module.PayPalClient, name, lambda self, _n=name, **kw: getattr(fake, _n)(**kw))
    return fake


def test_value_conversion():
    assert to_paypal_value(99, "USD") == "0.99"
    assert to_paypal_value(120, "JPY") == "120"
    assert from_paypal_value("0.99", "USD") == 99
    assert from_paypal_value("0.999", "USD") == -1


async def test_prepare_overseas_creates_paypal_order(client, db, stub, fake_paypal):
    await _seed(db)
    response = await _prepare(client, "US")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["provider"] == "paypal"
    assert body["paypal_client_id"] == "client-id-public"
    assert body["paypal_order_id"] == f"PP-{body['payment_id']}"
    assert body["currency"] == "USD" and body["portone_total_amount"] == 99
    assert ("create", body["payment_id"], 99, "USD") in fake_paypal.calls
    # 포트원 사전등록은 부르지 않는다.
    assert not [c for c in stub.calls if c[0] == "pre_register"]
    payment = await db.scalar(select(Payment).where(Payment.order_no == body["payment_id"]))
    assert payment.provider == "paypal"
    assert payment.status == PAYMENT_READY
    assert payment.provider_call_holder is None


async def test_prepare_in_korea_still_uses_portone(client, db, stub, fake_paypal):
    await _seed(db)
    body = (await _prepare(client, None)).json()
    assert body["provider"] == "portone"
    assert body["channel_key"] == CHANNEL_KEY
    assert fake_paypal.calls == []


async def test_dev_web_cannot_choose_paypal_in_korea(client, db, stub, fake_paypal, monkeypatch):
    await _seed(db)
    monkeypatch.setattr(get_settings(), "app_env", "dev")
    headers = {**_auth(1), "X-Client-Platform": "web", "X-Dev-Payment-Method": "paypal"}
    catalog = await client.get("/api/v1/credits/packages", headers=headers)
    assert catalog.status_code == 200, catalog.text
    assert catalog.json()["country"] == "KR"
    assert catalog.json()["payment_method"] == "card"
    assert catalog.json()["packages"] == [
        {"id": 5, "credits": 110, "price": 1000, "currency": "KRW"}
    ]
    response = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 5}, headers=headers,
    )
    assert response.status_code == 200, response.text
    order = response.json()
    assert order["country"] == "KR"
    assert order["provider"] == "portone"
    assert order["currency"] == "KRW"
    assert fake_paypal.calls == []
    assert [call for call in stub.calls if call[0] == "pre_register"]


async def test_korean_paypal_override_is_ignored_in_prod_and_apps(client, db, stub, fake_paypal, monkeypatch):
    await _seed(db)
    headers = {"X-Client-Platform": "web", "X-Dev-Payment-Method": "paypal"}
    monkeypatch.setattr(get_settings(), "app_env", "prod")
    catalog = await client.get("/api/v1/credits/packages", headers=headers)
    assert catalog.json()["payment_method"] == "card"
    order = await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 5},
        headers={**headers, **_auth(1)},
    )
    assert order.status_code == 200, order.text
    assert order.json()["provider"] == "portone"
    monkeypatch.setattr(get_settings(), "app_env", "dev")
    app_catalog = await client.get(
        "/api/v1/credits/packages",
        headers={"X-Client-Platform": "ios", "X-Dev-Payment-Method": "paypal"},
    )
    assert app_catalog.json().get("payment_method") is None
    assert fake_paypal.calls == []


async def test_complete_captures_and_grants_once(client, db, stub, fake_paypal):
    await _seed(db)
    order_no = (await _prepare(client, "US")).json()["payment_id"]
    fake_paypal.capture_result = _captured(order_no, "0.99", "USD")

    first = await client.post(f"/api/v1/payments/{order_no}/complete", headers=_auth(1))
    assert first.status_code == 200, first.text
    assert first.json()["status"] == PAYMENT_PAID
    second = await client.post(f"/api/v1/payments/{order_no}/complete", headers=_auth(1))
    assert second.json()["status"] == PAYMENT_PAID

    total, _paid, _free = await get_balance(db, 1)
    assert total == 110
    payment = await db.scalar(select(Payment).where(Payment.order_no == order_no))
    assert payment.pay_method == "PayPal"
    assert [c for c in fake_paypal.calls if c[0] == "capture"] == [
        ("capture", f"PP-{order_no}", order_no)
    ]


async def test_complete_before_approval_changes_nothing(client, db, stub, fake_paypal):
    await _seed(db)
    order_no = (await _prepare(client, "US")).json()["payment_id"]
    fake_paypal.capture_result = PayPalApiError(422, "UNPROCESSABLE_ENTITY", "ORDER_NOT_APPROVED", {})

    response = await client.post(f"/api/v1/payments/{order_no}/complete", headers=_auth(1))
    assert response.status_code == 200
    assert response.json()["status"] == PAYMENT_READY
    total, _paid, _free = await get_balance(db, 1)
    assert total == 0


async def test_complete_reads_order_when_already_captured(client, db, stub, fake_paypal):
    await _seed(db)
    order_no = (await _prepare(client, "US")).json()["payment_id"]
    captured = _captured(order_no, "0.99", "USD")

    async def already(**_kw):
        raise PayPalApiError(422, "UNPROCESSABLE_ENTITY", "ORDER_ALREADY_CAPTURED", {})

    fake_paypal.capture_order = already
    fake_paypal.capture_result = captured
    response = await client.post(f"/api/v1/payments/{order_no}/complete", headers=_auth(1))
    assert response.json()["status"] == PAYMENT_PAID


async def test_amount_mismatch_refunds_and_does_not_grant(client, db, stub, fake_paypal, db_session_factory):
    await _seed(db)
    order_no = (await _prepare(client, "US")).json()["payment_id"]
    fake_paypal.capture_result = _captured(order_no, "0.01", "USD")

    response = await client.post(f"/api/v1/payments/{order_no}/complete", headers=_auth(1))
    assert response.status_code == 400
    # 환불은 요청 안에서 직접 부르지 않는다 — "취소 요청됨"을 적고 worker 가 PayPal 에 건다.
    assert ("refund", "CAP-1", order_no) not in fake_paypal.calls
    payment = await db.scalar(select(Payment).where(Payment.order_no == order_no))
    await db.refresh(payment)
    assert payment.status == PAYMENT_CANCEL_REQUESTED

    worker = PaymentWorker(
        db_session_factory, stub, get_settings(), None, paypal=paypal_module.PayPalClient(get_settings(), httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    )
    assert await worker.run_once() is True
    assert ("refund", "CAP-1", order_no) in fake_paypal.calls
    await db.refresh(payment)
    assert payment.status == PAYMENT_CANCELLED
    total, _paid, _free = await get_balance(db, 1)
    assert total == 0


async def test_declined_marks_failed(client, db, stub, fake_paypal):
    await _seed(db)
    order_no = (await _prepare(client, "US")).json()["payment_id"]
    fake_paypal.capture_result = PayPalApiError(422, "UNPROCESSABLE_ENTITY", "INSTRUMENT_DECLINED", {})
    response = await client.post(f"/api/v1/payments/{order_no}/complete", headers=_auth(1))
    assert response.json()["status"] == PAYMENT_FAILED


async def test_self_cancel_goes_to_support(client, db, stub, fake_paypal):
    await _seed(db)
    order_no = (await _prepare(client, "US")).json()["payment_id"]
    response = await client.post(
        f"/api/v1/payments/{order_no}/cancel", json={"reason": "x"}, headers=_auth(1)
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "REFUND_VIA_SUPPORT"


# ── 만료 설정을 못 읽으면 결제를 열지 않는다 (2026-10-30 F01 ⑨) ─────────


async def test_prepare_refuses_paypal_order_when_credit_expiry_is_unavailable(
    client, db, stub, fake_paypal
):
    from tests.app_settings_seed import delete_app_setting

    await _seed(db)
    await delete_app_setting(db, "credit.paid_expire_months")

    response = await _prepare(client, "US")

    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "CREDIT_GRANT_UNAVAILABLE"
    assert fake_paypal.calls == []
    assert await db.scalar(select(Payment)) is None


async def test_complete_refunds_paypal_with_code_when_credit_expiry_vanished(
    client, db, stub, fake_paypal
):
    from tests.app_settings_seed import set_app_setting

    await _seed(db)
    order_no = (await _prepare(client, "US")).json()["payment_id"]
    fake_paypal.capture_result = _captured(order_no, "0.99", "USD")
    await set_app_setting(db, "credit.bonus_expire_days", "-1")

    response = await client.post(f"/api/v1/payments/{order_no}/complete", headers=_auth(1))

    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "CREDIT_GRANT_UNAVAILABLE"
    payment = await db.scalar(select(Payment).where(Payment.order_no == order_no))
    await db.refresh(payment)
    assert payment.status == PAYMENT_CANCEL_REQUESTED
    total, _paid, _free = await get_balance(db, 1)
    assert total == 0
