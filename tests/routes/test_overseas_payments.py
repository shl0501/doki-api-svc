"""해외 접속자 PayPal 결제.

국가는 `CloudFront-Viewer-Country` 로만 정한다. 여기서 보려는 것:

- KR(또는 헤더 없음)은 지금과 한 글자도 다르지 않다.
- 해외는 PayPal 채널·현지 통화·**최소 단위 정수** 금액으로 주문이 만들어진다.
- 확정은 포트원 조회의 금액과 **통화가 둘 다** 주문과 같을 때만 된다.
- 해외 결제는 KCP 본인인증 게이트를 거치지 않는다.

대역·픽스처는 `test_payments_api.py` 것을 그대로 쓴다.
"""

import pytest
from sqlalchemy import select

from app.models.credit.credit_package import CreditPackage
from app.models.credit.payment import PAYMENT_FAILED, PAYMENT_PAID, Payment
from app.models.member.member import Member
from app.services import app_settings
from app.services.credit import get_balance
from app.services.payment.region import format_amount, to_display, to_minor
from tests.app_settings_seed import set_app_setting
from tests.routes.test_payments_api import (  # noqa: F401 — 픽스처를 끌어온다
    CHANNEL_KEY,
    _auth,
    _paid_payload,
    adult_gate,
    portone_settings,
    stub,
)

PAYPAL_CHANNEL_KEY = "channel-key-paypal"
ORIGIN_SECRET = "origin-secret-for-tests"


@pytest.fixture(autouse=True)
def paypal_channel(portone_settings, monkeypatch):
    monkeypatch.setattr(
        portone_settings, "portone_paypal_channel_key", PAYPAL_CHANNEL_KEY, raising=False
    )
    monkeypatch.setattr(
        portone_settings, "cloudfront_origin_secret", ORIGIN_SECRET, raising=False
    )
    # `payment_available` 은 통신판매업 표시정보까지 갖춰야 참이다.
    for field, value in {
        "legal_business_registration_number": "123-45-67890",
        "legal_mail_order_registration_number": "2026-테스트-0001",
        "legal_address": "서울",
        "legal_phone": "010-0000-0000",
    }.items():
        monkeypatch.setattr(portone_settings, field, value, raising=False)
    return portone_settings


def _from(country: str, *, secret: str | None = ORIGIN_SECRET) -> dict[str, str]:
    """CloudFront 를 거친 요청 흉내. `secret=None` 이면 ALB 로 직접 온 요청이다."""
    headers = {"CloudFront-Viewer-Country": country}
    if secret is not None:
        headers["X-Origin-Verify"] = secret
    return headers


async def _seed(db, *, mid=1):
    db.add(Member(id=mid, status="active", email="buyer@example.com"))
    db.add(CreditPackage(id=5, paid_credit=100, bonus_credit=10, price=1000))
    await db.flush()


async def _prepare(client, country: str | None, *, mid=1):
    headers = {**_auth(mid), **(_from(country) if country else {})}
    return await client.post(
        "/api/v1/payments/prepare", json={"credit_package_id": 5}, headers=headers
    )


# ── 금액 단위 ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("amount", "currency", "minor"),
    [("0.99", "USD", 99), ("120", "JPY", 120), ("1.49", "AUD", 149), ("1000", "KRW", 1000)],
)
def test_minor_unit_conversion(amount, currency, minor):
    assert to_minor(amount, currency) == minor


def test_minor_unit_rejects_finer_than_the_currency():
    with pytest.raises(ValueError):
        to_minor("120.5", "JPY")
    with pytest.raises(ValueError):
        to_minor("0.999", "USD")


def test_display_and_format():
    assert to_display(99, "USD") == 0.99
    assert to_display(120, "JPY") == 120
    assert format_amount(99, "USD") == "0.99 USD"
    assert format_amount(1000, "KRW") == "1,000 KRW"


@pytest.mark.parametrize(
    "value",
    [
        '{"5":{"USD":0.99}}',  # 숫자로 적으면 float 오차가 숨는다
        '{"5":{"XYZ":"1"}}',
        '{"5":{"JPY":"120.5"}}',
        '{"abc":{"USD":"1"}}',
    ],
)
async def test_bad_price_table_is_rejected(db, value):
    await set_app_setting(db, "payment.overseas.prices", value)
    with pytest.raises(app_settings.AppSettingInvalid):
        await app_settings.get(db, app_settings.PAYMENT_OVERSEAS_PRICES)


@pytest.mark.parametrize(
    "value", ['{"US":"USD"}', '{"*":"USD","KR":"USD"}', '{"*":"INR"}', '{"*":"USD","USA":"USD"}']
)
async def test_bad_country_table_is_rejected(db, value):
    await set_app_setting(db, "payment.overseas.country_currency", value)
    with pytest.raises(app_settings.AppSettingInvalid):
        await app_settings.get(db, app_settings.PAYMENT_OVERSEAS_COUNTRY_CURRENCY)


# ── 가격표 ────────────────────────────────────────────────────────


async def test_packages_without_country_stay_korean(client, db):
    await _seed(db)
    body = (await client.get("/api/v1/credits/packages")).json()
    assert body["country"] == "KR"
    assert body["payment_method"] == "card"
    assert body["payment_available"] is True
    assert body["packages"] == [{"id": 5, "credits": 110, "price": 1000, "currency": "KRW"}]


@pytest.mark.parametrize(
    ("country", "price", "currency"),
    [
        ("US", 0.99, "USD"),
        ("JP", 120, "JPY"),
        ("DE", 0.99, "EUR"),
        ("GB", 0.89, "GBP"),
        ("AU", 1.49, "AUD"),
        ("CA", 1.29, "CAD"),
        ("IN", 0.99, "USD"),  # 표에 없는 나라는 "*"(USD)
    ],
)
async def test_packages_are_priced_in_local_currency(client, db, country, price, currency):
    await _seed(db)
    body = (await client.get("/api/v1/credits/packages", headers=_from(country))).json()
    assert body["country"] == country
    assert body["payment_method"] == "paypal"
    assert body["payment_available"] is True
    assert body["packages"] == [
        {"id": 5, "credits": 110, "price": price, "currency": currency}
    ]


async def test_overseas_packages_without_a_local_price_are_left_out(client, db):
    await _seed(db)
    db.add(CreditPackage(id=6, paid_credit=300, bonus_credit=30, price=3300))
    await db.flush()
    body = (await client.get("/api/v1/credits/packages", headers=_from("US"))).json()
    assert [p["id"] for p in body["packages"]] == [5]


async def test_overseas_is_unavailable_without_paypal_channel(client, db, monkeypatch, paypal_channel):
    await _seed(db)
    monkeypatch.setattr(paypal_channel, "portone_paypal_channel_key", "", raising=False)
    body = (await client.get("/api/v1/credits/packages", headers=_from("US"))).json()
    assert body["payment_available"] is False
    kr = (await client.get("/api/v1/credits/packages")).json()
    assert kr["payment_available"] is True


async def test_garbage_country_header_falls_back_to_korea(client, db):
    await _seed(db)
    body = (await client.get("/api/v1/credits/packages", headers=_from("usa"))).json()
    assert body["country"] == "KR"


async def test_debug_country_override_only_in_debug(client, db, monkeypatch, portone_settings):
    await _seed(db)
    monkeypatch.setattr(portone_settings, "debug", False, raising=False)
    body = (
        await client.get("/api/v1/credits/packages", headers={"X-Debug-Country": "JP"})
    ).json()
    assert body["country"] == "KR"
    monkeypatch.setattr(portone_settings, "debug", True, raising=False)
    body = (
        await client.get("/api/v1/credits/packages", headers={"X-Debug-Country": "JP"})
    ).json()
    assert body["country"] == "JP"


# ── 준비 ──────────────────────────────────────────────────────────


async def test_prepare_in_korea_is_unchanged(client, db, stub):
    await _seed(db)
    response = await _prepare(client, None)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["channel_key"] == CHANNEL_KEY
    assert body["total_amount"] == 1000
    assert body["portone_total_amount"] == 1000
    assert body["currency"] == "KRW"
    assert body["payment_method"] == "card"
    assert body["pay_method"] == "CARD"
    assert body["ui_type"] is None
    assert body["order_name"] == "크레딧 110개"


@pytest.mark.parametrize(
    ("country", "display", "minor", "currency"),
    [("US", 0.99, 99, "USD"), ("JP", 120, 120, "JPY"), ("DE", 0.99, 99, "EUR")],
)
async def test_prepare_overseas_uses_paypal_and_minor_units(
    client, db, stub, country, display, minor, currency
):
    await _seed(db)
    response = await _prepare(client, country)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["channel_key"] == PAYPAL_CHANNEL_KEY
    assert body["billing_channel_key"] is None
    assert body["payment_method"] == "paypal"
    assert body["ui_type"] == "PAYPAL_SPB"
    assert body["pay_method"] is None
    assert body["country"] == country
    assert body["currency"] == currency
    assert body["total_amount"] == display
    assert body["portone_total_amount"] == minor
    assert body["order_name"] == "110 Credits"

    assert ("pre_register", body["payment_id"], minor, currency) in stub.calls
    payment = await db.scalar(select(Payment).where(Payment.order_no == body["payment_id"]))
    assert int(payment.amount) == minor
    assert payment.currency == currency
    assert payment.granted_paid_credit == 100 and payment.granted_bonus_credit == 10


async def test_prepare_overseas_closed_without_paypal_channel(
    client, db, stub, monkeypatch, paypal_channel
):
    await _seed(db)
    monkeypatch.setattr(paypal_channel, "portone_paypal_channel_key", "", raising=False)
    response = await _prepare(client, "US")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "PAYMENT_METHOD_UNAVAILABLE"
    assert stub.calls == []


async def test_prepare_overseas_rejects_package_without_local_price(client, db, stub):
    await _seed(db)
    db.add(CreditPackage(id=6, paid_credit=300, bonus_credit=30, price=3300))
    await db.flush()
    response = await client.post(
        "/api/v1/payments/prepare",
        json={"credit_package_id": 6},
        headers={**_auth(1), **_from("US")},
    )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "NOT_AVAILABLE_IN_REGION"


async def test_overseas_prepare_skips_identity_gate(client, db, stub, adult_gate):
    """KCP 는 한국 번호 전용이다. 해외 결제에 본인인증을 걸면 출구가 없다."""
    await _seed(db)
    assert (await _prepare(client, "US")).status_code == 200
    kr = await _prepare(client, None)
    assert kr.status_code == 403
    assert kr.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"


async def test_same_idempotency_key_from_another_country_conflicts(client, db, stub):
    await _seed(db)
    key = {"Idempotency-Key": "same-click"}
    first = await client.post(
        "/api/v1/payments/prepare",
        json={"credit_package_id": 5},
        headers={**_auth(1), **key},
    )
    assert first.status_code == 200
    second = await client.post(
        "/api/v1/payments/prepare",
        json={"credit_package_id": 5},
        headers={**_auth(1), **key, **_from("US")},
    )
    assert second.status_code == 409


async def test_price_change_applies_to_the_next_order(client, db, stub):
    await _seed(db)
    await set_app_setting(db, "payment.overseas.prices", '{"5":{"USD":"1.09"}}')
    body = (await _prepare(client, "US")).json()
    assert body["portone_total_amount"] == 109


# ── 확정 ──────────────────────────────────────────────────────────


def _paypal_payload(order_id, *, amount, currency):
    payload = _paid_payload(order_id=order_id, amount=amount)
    payload["currency"] = currency
    payload["method"] = {"type": "PaymentMethodEasyPay", "provider": "PAYPAL"}
    return payload


async def test_complete_overseas_grants_credits(client, db, stub):
    await _seed(db)
    order_id = (await _prepare(client, "US")).json()["payment_id"]
    stub.payments[order_id] = _paypal_payload(order_id, amount=99, currency="USD")

    response = await client.post(f"/api/v1/payments/{order_id}/complete", headers=_auth(1))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == PAYMENT_PAID
    assert body["amount"] == 99
    assert body["display_amount"] == 0.99
    assert body["currency"] == "USD"
    total, _paid, _free = await get_balance(db, 1)
    assert total == 110


async def test_complete_rejects_same_number_in_other_currency(client, db, stub):
    """99 USD(센트) 주문이 99 JPY 로 결제되면 금액 숫자는 같아도 다른 돈이다."""
    await _seed(db)
    order_id = (await _prepare(client, "US")).json()["payment_id"]
    stub.payments[order_id] = _paypal_payload(order_id, amount=99, currency="JPY")

    response = await client.post(f"/api/v1/payments/{order_id}/complete", headers=_auth(1))
    assert response.status_code == 400
    assert ("cancel", order_id, "결제 금액 불일치", None) in stub.calls
    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    assert payment.status == PAYMENT_FAILED
    total, _paid, _free = await get_balance(db, 1)
    assert total == 0


async def test_complete_rejects_major_unit_amount(client, db, stub):
    """포트원이 1(달러)로 알려 오면 99(센트) 주문과 다르다 — 단위 착오를 잡는다."""
    await _seed(db)
    order_id = (await _prepare(client, "US")).json()["payment_id"]
    stub.payments[order_id] = _paypal_payload(order_id, amount=1, currency="USD")
    response = await client.post(f"/api/v1/payments/{order_id}/complete", headers=_auth(1))
    assert response.status_code == 400


async def test_overseas_cancel_refunds_in_minor_units(client, db, stub):
    await _seed(db)
    order_id = (await _prepare(client, "US")).json()["payment_id"]
    stub.payments[order_id] = _paypal_payload(order_id, amount=99, currency="USD")
    await client.post(f"/api/v1/payments/{order_id}/complete", headers=_auth(1))

    response = await client.post(
        f"/api/v1/payments/{order_id}/cancel", json={"reason": "변심"}, headers=_auth(1)
    )
    assert response.status_code == 200, response.text
    assert response.json()["cancelled_amount"] == 99
    assert response.json()["status"] == "CANCELLED"
    total, _paid, _free = await get_balance(db, 1)
    assert total == 0


# ── 국가 헤더 위조 ────────────────────────────────────────────────


async def test_country_header_without_origin_secret_is_ignored(client, db):
    """ALB 로 직접 와서 국가만 적어 보내면 KR 이다 — 해외 위장으로 본인인증을 못 건너뛴다."""
    await _seed(db)
    body = (await client.get("/api/v1/credits/packages", headers=_from("US", secret=None))).json()
    assert body["country"] == "KR"


async def test_country_header_with_wrong_origin_secret_is_ignored(client, db):
    await _seed(db)
    body = (await client.get("/api/v1/credits/packages", headers=_from("US", secret="guess"))).json()
    assert body["country"] == "KR"


async def test_country_detection_is_off_until_origin_secret_is_set(
    client, db, monkeypatch, paypal_channel
):
    await _seed(db)
    monkeypatch.setattr(paypal_channel, "cloudfront_origin_secret", "", raising=False)
    body = (await client.get("/api/v1/credits/packages", headers=_from("US", secret=""))).json()
    assert body["country"] == "KR"


async def test_spoofed_country_cannot_skip_identity_gate(client, db, stub, adult_gate):
    await _seed(db)
    response = await client.post(
        "/api/v1/payments/prepare",
        json={"credit_package_id": 5},
        headers={**_auth(1), **_from("US", secret="guess")},
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"


def test_viewer_location_returns_country_and_subdivision(paypal_channel):
    from starlette.requests import Request

    from app.services.payment.region import viewer_location

    def request(headers):
        raw = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
        return Request({"type": "http", "headers": raw})

    trusted = {**_from("US"), "CloudFront-Viewer-Country-Region": "ca"}
    assert viewer_location(request(trusted), paypal_channel) == ("US", "CA")
    assert viewer_location(request(_from("US", secret=None)), paypal_channel) == ("KR", None)
    assert viewer_location(request({}), paypal_channel) == ("KR", None)
