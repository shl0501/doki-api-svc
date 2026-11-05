"""인앱결제 라우트 — 지급·멱등·회수·스위치·설정 없음.

애플 서명 검증은 `tests/services/test_apple_iap_verifier.py` 가 실제 체인으로 본다. 여기서는
검증기를 대역으로 바꿔 "검증을 통과한 거래를 어떻게 다루는가"만 본다. 구글 API 도 대역이다.
"""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.api.routes.payments_iap import get_apple_verifier, get_google_play_client
from app.config import get_settings
from app.main import app
from app.models.credit.credit_lot import CreditLot
from app.models.credit.credit_package import CreditPackage
from app.models.credit.payment import PAYMENT_CANCELLED, PAYMENT_PAID, Payment
from app.models.member.member import Member
from app.services.auth import create_access_token
from app.services.credit import get_balance, spend_credits
from app.services.member.delete import delete_me
from app.services.payment.iap.apple import AppleNotification, AppleTransaction, account_token_for
from app.services.payment.iap.errors import IapInvalidPurchase, IapStoreUnavailable
from app.services.payment.iap.google import forget_rejections
from app.services.payment.iap.grant import (
    PROVIDER_APPLE,
    PROVIDER_GOOGLE,
    StorePurchase,
    google_token_key,
)
from tests.app_settings_seed import set_app_setting

IOS_110 = "com.dokilabs.credits.110"
AND_110 = "credits_110"
RTDN_TOKEN = "rtdn-secret-token"


def _auth(mid: int) -> dict:
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _seed(db, *, mids=(1,), price=1000):
    for mid in mids:
        db.add(Member(id=mid, status="active"))
    db.add(CreditPackage(id=5, paid_credit=100, bonus_credit=10, price=price))
    await db.flush()
    await db.commit()


def _apple_tx(
    *,
    transaction_id="2000000001",
    product_id=IOS_110,
    environment="Sandbox",
    revoked=False,
    transaction_type="Consumable",
    app_account_token=None,
) -> AppleTransaction:
    return AppleTransaction(
        purchase=StorePurchase(
            provider=PROVIDER_APPLE,
            platform="ios",
            transaction_key=transaction_id,
            product_id=product_id,
            environment=environment,
            order_id=transaction_id,
            currency="KRW",
            amount=Decimal("1000"),
            raw={"transactionId": transaction_id, **({"appAccountToken": str(app_account_token)} if app_account_token is not None else {})},
        ),
        bundle_id="com.dokilabs.dokilabs",
        transaction_type=transaction_type,
        revoked=revoked,
    )


class FakeAppleVerifier:
    def __init__(self) -> None:
        self.transactions: dict[str, AppleTransaction] = {}
        self.notifications: dict[str, AppleNotification] = {}

    def verify_transaction(self, token: str) -> AppleTransaction:
        if token not in self.transactions:
            raise IapInvalidPurchase("bad signature")
        return self.transactions[token]

    def verify_notification(self, token: str) -> AppleNotification:
        if token not in self.notifications:
            raise IapInvalidPurchase("bad signature")
        return self.notifications[token]


class FakeGooglePlay:
    def __init__(self) -> None:
        self.purchases: dict[tuple[str, str], dict] = {}
        self.orders: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []

    async def get_product_purchase(self, product_id: str, token: str) -> dict:
        self.calls.append((product_id, token))
        if (product_id, token) not in self.purchases:
            raise IapInvalidPurchase("unknown token")
        return self.purchases[(product_id, token)]

    async def get_order(self, order_id: str) -> dict:
        if order_id not in self.orders:
            raise IapStoreUnavailable("order lookup failed")
        return self.orders[order_id]


@pytest.fixture(autouse=True)
def fresh_rejection_memory():
    forget_rejections()
    yield
    forget_rejections()


@pytest.fixture
def apple():
    fake = FakeAppleVerifier()
    app.dependency_overrides[get_apple_verifier] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_apple_verifier, None)


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setattr(get_settings(), "google_play_package_name", "com.dokilabs.android")
    monkeypatch.setattr(get_settings(), "google_rtdn_token", RTDN_TOKEN)
    fake = FakeGooglePlay()
    app.dependency_overrides[get_google_play_client] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_google_play_client, None)


async def _payment(db, provider, key) -> Payment:
    db.expire_all()
    return await db.scalar(
        select(Payment).where(Payment.provider == provider, Payment.provider_payment_id == key)
    )


# ── 애플 지급 ─────────────────────────────────────────────────────


async def test_apple_purchase_grants_credits_and_records_the_store_payment(client, db, apple):
    await _seed(db)
    apple.transactions["jws-1"] = _apple_tx()

    response = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"status": "granted", "credits_granted": 110, "balance": 110}
    payment = await _payment(db, PROVIDER_APPLE, "2000000001")
    assert payment.status == PAYMENT_PAID
    assert payment.order_no is None  # 포트원 라우트가 닿지 않는다
    assert payment.credit_package_id == 5
    assert payment.store_product_id == IOS_110
    assert payment.store_environment == "Sandbox"
    assert payment.currency == "KRW" and int(payment.amount) == 1000
    assert (payment.granted_paid_credit, payment.granted_bonus_credit) == (100, 10)


async def test_apple_purchased_credits_never_expire_even_when_web_expiry_is_configured(client, db, apple):
    await _seed(db)
    await set_app_setting(db, "credit.paid_expire_months", "12")
    await set_app_setting(db, "credit.bonus_expire_days", "30")
    apple.transactions["jws-1"] = _apple_tx()
    response = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )
    assert response.status_code == 200
    lots = list(await db.scalars(select(CreditLot).order_by(CreditLot.id)))
    assert {lot.credit_type for lot in lots} == {"paid", "free"}
    assert all(lot.expires_at is None for lot in lots)
    history = await client.get("/api/v1/members/me/payments", headers=_auth(1))
    assert history.json()["items"][0]["expires_at"] is None


async def test_same_apple_transaction_twice_grants_once(client, db, apple):
    await _seed(db)
    apple.transactions["jws-1"] = _apple_tx()
    first = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )
    second = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )

    assert first.json()["status"] == "granted"
    assert second.status_code == 200
    assert second.json() == {"status": "already_granted", "credits_granted": 110, "balance": 110}
    assert (await get_balance(db, 1))[0] == 110


async def test_apple_transaction_used_by_another_member_is_refused(client, db, apple):
    await _seed(db, mids=(1, 2))
    apple.transactions["jws-1"] = _apple_tx()
    await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )

    response = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(2)
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "PURCHASE_ALREADY_USED"
    assert (await get_balance(db, 2))[0] == 0


async def test_apple_bad_signature_is_400(client, db, apple):
    await _seed(db)
    response = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "forged"}, headers=_auth(1)
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "INVALID_PURCHASE"


async def test_apple_unknown_product_is_refused(client, db, apple):
    await _seed(db)
    apple.transactions["jws-1"] = _apple_tx(product_id="com.dokilabs.credits.unknown")
    response = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "UNKNOWN_PRODUCT"


async def test_apple_revoked_or_non_consumable_transaction_is_refused(client, db, apple):
    await _seed(db)
    apple.transactions["revoked"] = _apple_tx(revoked=True)
    apple.transactions["sub"] = _apple_tx(transaction_id="9", transaction_type="Auto-Renewable Subscription")
    revoked = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "revoked"}, headers=_auth(1)
    )
    sub = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "sub"}, headers=_auth(1)
    )
    assert revoked.status_code == 409
    assert revoked.json()["detail"]["code"] == "PURCHASE_REVOKED"
    assert sub.status_code == 400
    assert (await get_balance(db, 1))[0] == 0


async def test_store_purchase_of_a_package_taken_off_sale_is_still_granted(client, db, apple):
    """스토어는 이미 돈을 받았다. 매핑이 살아 있으면 판매 꺼진(가격 0) 패키지라도 준다."""
    await _seed(db, price=0)
    apple.transactions["jws-1"] = _apple_tx()
    response = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )
    assert response.status_code == 200
    assert response.json()["credits_granted"] == 110


async def test_iap_switch_off_is_503(client, db, apple, google):
    await _seed(db)
    await set_app_setting(db, "payment.iap_enabled", "false")
    apple.transactions["jws-1"] = _apple_tx()

    a = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )
    g = await client.post(
        "/api/v1/payments/iap/google",
        json={"product_id": AND_110, "purchase_token": "tok"},
        headers=_auth(1),
    )

    assert (a.status_code, a.json()["detail"]["code"]) == (503, "IAP_DISABLED")
    assert (g.status_code, g.json()["detail"]["code"]) == (503, "IAP_DISABLED")
    assert google.calls == []


async def test_missing_store_keys_are_503(client, db, monkeypatch):
    await _seed(db)
    settings = get_settings()
    monkeypatch.setattr(settings, "apple_iap_bundle_id", "")
    monkeypatch.setattr(settings, "google_play_package_name", "")
    monkeypatch.setattr(settings, "google_play_service_account_json", "")
    monkeypatch.setattr(settings, "google_rtdn_token", "")

    a = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "x"}, headers=_auth(1)
    )
    g = await client.post(
        "/api/v1/payments/iap/google",
        json={"product_id": AND_110, "purchase_token": "tok"},
        headers=_auth(1),
    )
    n = await client.post("/api/v1/payments/iap/apple/notifications", json={"signedPayload": "x"})
    r = await client.post("/api/v1/payments/iap/google/rtdn?token=x", json={})

    assert [x.status_code for x in (a, g, n, r)] == [503, 503, 503, 503]
    assert a.json()["detail"]["code"] == "IAP_NOT_CONFIGURED"


async def test_production_apple_config_without_app_apple_id_is_not_ready(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "apple_iap_bundle_id", "com.dokilabs.dokilabs")
    monkeypatch.setattr(settings, "apple_iap_environment", "Production")
    monkeypatch.setattr(settings, "apple_iap_app_apple_id", "")
    assert settings.apple_iap_ready is False
    monkeypatch.setattr(settings, "apple_iap_app_apple_id", "1234567890")
    assert settings.apple_iap_ready is True
    monkeypatch.setattr(settings, "apple_iap_environment", "Sandbox")
    monkeypatch.setattr(settings, "apple_iap_app_apple_id", "")
    assert settings.apple_iap_ready is True


async def test_iap_ignores_the_adult_payment_gate(client, db, apple, monkeypatch):
    monkeypatch.setattr(get_settings(), "payment_adult_required", True)
    await _seed(db)
    apple.transactions["jws-1"] = _apple_tx()
    response = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )
    assert response.status_code == 200


async def test_iap_requires_login(client, db, apple):
    await _seed(db)
    response = await client.post("/api/v1/payments/iap/apple", json={"signed_transaction": "x"})
    assert response.status_code == 401


# ── 애플 환불 회수 ────────────────────────────────────────────────


def _refund(apple: FakeAppleVerifier, tx: AppleTransaction, *, kind="REFUND", token="n-1"):
    apple.notifications[token] = AppleNotification(
        notification_type=kind, subtype=None, environment="Sandbox", transaction=tx
    )
    return {"signedPayload": token}


async def test_apple_refund_notification_revokes_credits_once(client, db, apple):
    await _seed(db)
    tx = _apple_tx()
    apple.transactions["jws-1"] = tx
    await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )

    body = _refund(apple, _apple_tx(revoked=True))
    first = await client.post("/api/v1/payments/iap/apple/notifications", json=body)
    second = await client.post("/api/v1/payments/iap/apple/notifications", json=body)

    assert (first.status_code, second.status_code) == (200, 200)
    assert (await get_balance(db, 1))[0] == 0
    payment = await _payment(db, PROVIDER_APPLE, "2000000001")
    assert payment.status == PAYMENT_CANCELLED
    assert payment.cancelled_amount == 1000

    again = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )
    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "PURCHASE_REVOKED"


async def test_apple_refund_takes_back_only_what_is_left(client, db, apple):
    await _seed(db)
    apple.transactions["jws-1"] = _apple_tx()
    await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )
    await spend_credits(db, member_id=1, amount=80, reason="test")
    await db.commit()

    await client.post(
        "/api/v1/payments/iap/apple/notifications", json=_refund(apple, _apple_tx(revoked=True))
    )

    assert (await get_balance(db, 1))[0] == 0  # 음수로 내려가지 않는다


async def test_apple_refund_before_grant_blocks_the_later_grant(client, db, apple):
    await _seed(db)
    await client.post(
        "/api/v1/payments/iap/apple/notifications", json=_refund(apple, _apple_tx(revoked=True))
    )
    apple.transactions["jws-1"] = _apple_tx()

    response = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )

    assert response.status_code == 409
    assert (await get_balance(db, 1))[0] == 0


async def test_apple_refund_before_grant_is_kept_without_any_member(client, db, apple):
    """누가 샀는지 모르는 환불은 회원 없는 당사자 몫으로 남는다. 요청한 회원에게 묶이지 않는다."""
    await _seed(db)
    await client.post(
        "/api/v1/payments/iap/apple/notifications", json=_refund(apple, _apple_tx(revoked=True))
    )

    payment = await _payment(db, PROVIDER_APPLE, "2000000001")
    assert payment.status == PAYMENT_CANCELLED
    assert payment.party_id != 1
    assert await db.get(Member, payment.party_id) is None


async def test_withdrawn_accounts_purchase_is_not_granted_to_a_new_account(client, db, apple):
    await _seed(db, mids=(1, 2))
    apple.transactions["jws-1"] = _apple_tx()
    await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )
    assert await delete_me(db, 1) is True

    response = await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(2)
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "PURCHASE_ALREADY_USED"
    assert (await get_balance(db, 2))[0] == 0


async def test_apple_refund_after_withdrawal_is_recorded(client, db, apple):
    await _seed(db)
    apple.transactions["jws-1"] = _apple_tx()
    await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )
    assert await delete_me(db, 1) is True

    response = await client.post(
        "/api/v1/payments/iap/apple/notifications", json=_refund(apple, _apple_tx(revoked=True))
    )

    assert response.status_code == 200
    payment = await _payment(db, PROVIDER_APPLE, "2000000001")
    assert payment.status == PAYMENT_CANCELLED
    assert payment.party_id == 1


async def test_apple_other_notifications_are_acknowledged_without_change(client, db, apple):
    await _seed(db)
    apple.transactions["jws-1"] = _apple_tx()
    await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )
    response = await client.post(
        "/api/v1/payments/iap/apple/notifications",
        json=_refund(apple, _apple_tx(), kind="CONSUMPTION_REQUEST"),
    )
    assert response.status_code == 200
    assert (await get_balance(db, 1))[0] == 110


async def test_apple_forged_notification_is_400(client, db, apple):
    response = await client.post(
        "/api/v1/payments/iap/apple/notifications", json={"signedPayload": "forged"}
    )
    assert response.status_code == 400


async def test_refund_still_works_when_iap_switch_is_off(client, db, apple):
    await _seed(db)
    apple.transactions["jws-1"] = _apple_tx()
    await client.post(
        "/api/v1/payments/iap/apple", json={"signed_transaction": "jws-1"}, headers=_auth(1)
    )
    await set_app_setting(db, "payment.iap_enabled", "false")
    await client.post(
        "/api/v1/payments/iap/apple/notifications", json=_refund(apple, _apple_tx(revoked=True))
    )
    assert (await get_balance(db, 1))[0] == 0


# ── 구글 ─────────────────────────────────────────────────────────


def _google_purchase(state=0, *, purchase_type=None, order_id="GPA.1111-2222-3333-44444"):
    body = {
        "kind": "androidpublisher#productPurchase",
        "purchaseTimeMillis": "1791331200000",
        "purchaseState": state,
        "consumptionState": 0,
        "orderId": order_id,
        "acknowledgementState": 0,
        "regionCode": "KR",
    }
    if purchase_type is not None:
        body["purchaseType"] = purchase_type
    return body


def _google_order(currency="INR", units="19", nanos=None):
    total = {"currencyCode": currency, "units": units}
    if nanos is not None:
        total["nanos"] = nanos
    return {"orderId": "GPA.1111-2222-3333-44444", "state": "PROCESSED", "total": total}


async def test_google_purchase_grants_once(client, db, google):
    await _seed(db)
    google.purchases[(AND_110, "tok-1")] = _google_purchase(purchase_type=0)
    google.orders["GPA.1111-2222-3333-44444"] = _google_order(units="19", nanos=500000000)
    body = {"product_id": AND_110, "purchase_token": "tok-1"}

    first = await client.post("/api/v1/payments/iap/google", json=body, headers=_auth(1))
    second = await client.post("/api/v1/payments/iap/google", json=body, headers=_auth(1))

    assert first.json() == {"status": "granted", "credits_granted": 110, "balance": 110}
    assert second.json() == {"status": "already_granted", "credits_granted": 110, "balance": 110}
    payments = list(await db.scalars(select(Payment).where(Payment.provider == PROVIDER_GOOGLE)))
    assert len(payments) == 1
    payment = payments[0]
    assert payment.store_environment == "Test"
    assert payment.store_order_id == "GPA.1111-2222-3333-44444"
    assert payment.currency == "INR" and payment.amount == Decimal("19.50")  # 주문 조회의 total
    raw = json.loads(payment.raw_response)
    assert raw["purchaseToken"] == "tok-1"
    assert raw["order"]["state"] == "PROCESSED"


async def test_google_purchase_is_granted_without_amount_when_order_lookup_fails(
    client, db, google
):
    await _seed(db)
    google.purchases[(AND_110, "tok-1")] = _google_purchase()  # orders 에 없음 → 조회 실패
    body = {"product_id": AND_110, "purchase_token": "tok-1"}

    response = await client.post("/api/v1/payments/iap/google", json=body, headers=_auth(1))

    assert response.json() == {"status": "granted", "credits_granted": 110, "balance": 110}
    payment = await _payment(db, PROVIDER_GOOGLE, google_token_key("tok-1"))
    assert payment.amount is None and payment.currency is None
    assert "order" not in json.loads(payment.raw_response)


async def test_google_pending_and_cancelled_purchases_are_not_granted(client, db, google):
    await _seed(db)
    google.purchases[(AND_110, "pending")] = _google_purchase(2)
    google.purchases[(AND_110, "cancelled")] = _google_purchase(1)
    pending = await client.post(
        "/api/v1/payments/iap/google",
        json={"product_id": AND_110, "purchase_token": "pending"},
        headers=_auth(1),
    )
    cancelled = await client.post(
        "/api/v1/payments/iap/google",
        json={"product_id": AND_110, "purchase_token": "cancelled"},
        headers=_auth(1),
    )
    assert (pending.status_code, pending.json()["detail"]["code"]) == (409, "PURCHASE_PENDING")
    assert (cancelled.status_code, cancelled.json()["detail"]["code"]) == (409, "PURCHASE_REVOKED")
    assert (await get_balance(db, 1))[0] == 0


async def test_google_unknown_product_is_refused_before_asking_google(client, db, google):
    await _seed(db)
    response = await client.post(
        "/api/v1/payments/iap/google",
        json={"product_id": "credits_999", "purchase_token": "tok"},
        headers=_auth(1),
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "UNKNOWN_PRODUCT"
    assert google.calls == []


async def test_google_invalid_token_is_400_and_not_asked_again(client, db, google):
    await _seed(db)
    body = {"product_id": AND_110, "purchase_token": "nope"}
    first = await client.post("/api/v1/payments/iap/google", json=body, headers=_auth(1))
    second = await client.post("/api/v1/payments/iap/google", json=body, headers=_auth(1))
    assert (first.status_code, first.json()["detail"]["code"]) == (400, "INVALID_PURCHASE")
    assert (second.status_code, second.json()["detail"]["code"]) == (400, "INVALID_PURCHASE")
    assert google.calls == [(AND_110, "nope")]


async def test_google_pending_purchase_is_asked_again(client, db, google):
    await _seed(db)
    google.purchases[(AND_110, "tok-1")] = _google_purchase(2)
    body = {"product_id": AND_110, "purchase_token": "tok-1"}
    await client.post("/api/v1/payments/iap/google", json=body, headers=_auth(1))
    google.purchases[(AND_110, "tok-1")] = _google_purchase(0)
    response = await client.post("/api/v1/payments/iap/google", json=body, headers=_auth(1))
    assert response.json()["status"] == "granted"
    assert len(google.calls) == 2


async def test_google_already_granted_token_does_not_call_google_again(client, db, google):
    await _seed(db)
    google.purchases[(AND_110, "tok-1")] = _google_purchase()
    body = {"product_id": AND_110, "purchase_token": "tok-1"}
    await client.post("/api/v1/payments/iap/google", json=body, headers=_auth(1))
    await client.post("/api/v1/payments/iap/google", json=body, headers=_auth(1))
    assert len(google.calls) == 1


def _rtdn(notification: dict) -> dict:
    return {
        "message": {
            "data": base64.b64encode(json.dumps(notification).encode()).decode(),
            "messageId": "1",
        },
        "subscription": "projects/p/subscriptions/s",
    }


def _voided(token="tok-1", package="com.dokilabs.android"):
    return _rtdn(
        {
            "version": "1.0",
            "packageName": package,
            "eventTimeMillis": "1791331200000",
            "voidedPurchaseNotification": {
                "purchaseToken": token,
                "orderId": "GPA.1111-2222-3333-44444",
                "productType": 2,
                "refundType": 1,
            },
        }
    )


async def test_google_rtdn_voided_purchase_revokes_credits(client, db, google):
    await _seed(db)
    google.purchases[(AND_110, "tok-1")] = _google_purchase()
    await client.post(
        "/api/v1/payments/iap/google",
        json={"product_id": AND_110, "purchase_token": "tok-1"},
        headers=_auth(1),
    )

    response = await client.post(f"/api/v1/payments/iap/google/rtdn?token={RTDN_TOKEN}", json=_voided())

    assert response.status_code == 200
    assert (await get_balance(db, 1))[0] == 0
    payments = list(await db.scalars(select(Payment).where(Payment.provider == PROVIDER_GOOGLE)))
    assert payments[0].status == PAYMENT_CANCELLED


async def test_google_rtdn_needs_the_token(client, db, google):
    await _seed(db)
    google.purchases[(AND_110, "tok-1")] = _google_purchase()
    await client.post(
        "/api/v1/payments/iap/google",
        json={"product_id": AND_110, "purchase_token": "tok-1"},
        headers=_auth(1),
    )
    wrong = await client.post("/api/v1/payments/iap/google/rtdn?token=guess", json=_voided())
    missing = await client.post("/api/v1/payments/iap/google/rtdn", json=_voided())
    other_package = await client.post(
        f"/api/v1/payments/iap/google/rtdn?token={RTDN_TOKEN}", json=_voided(package="com.other")
    )
    assert (wrong.status_code, missing.status_code, other_package.status_code) == (401, 401, 200)
    assert (await get_balance(db, 1))[0] == 110


async def test_google_rtdn_ignores_test_and_garbage_messages(client, db, google):
    test = _rtdn({"version": "1.0", "packageName": "com.dokilabs.android", "testNotification": {"version": "1.0"}})
    a = await client.post(f"/api/v1/payments/iap/google/rtdn?token={RTDN_TOKEN}", json=test)
    b = await client.post(f"/api/v1/payments/iap/google/rtdn?token={RTDN_TOKEN}", json={"message": {}})
    assert (a.status_code, b.status_code) == (200, 200)


# ── 패키지 목록 ───────────────────────────────────────────────────


async def test_packages_for_web_carry_no_store_product_ids(client, db):
    """웹은 스토어 상품 ID 를 받지 않는다. 지역 가격 필드(국가·결제수단)는 해외 결제(PayPal)가 낸다."""
    await _seed(db)
    db.add(CreditPackage(id=6, paid_credit=300, bonus_credit=0, price=3000))
    await db.flush()
    response = await client.get("/api/v1/credits/packages", headers={"X-Client-Platform": "web"})
    body = response.json()
    assert body["packages"] == [
        {"id": 5, "credits": 110, "price": 1000, "currency": "KRW"},
        {"id": 6, "credits": 300, "price": 3000, "currency": "KRW"},
    ]
    assert (body["country"], body["payment_method"]) == ("KR", "card")


async def test_packages_for_apps_carry_store_product_ids(client, db):
    await _seed(db)
    db.add(CreditPackage(id=6, paid_credit=300, bonus_credit=0, price=3000))
    await db.flush()

    ios = await client.get("/api/v1/credits/packages", headers={"X-Client-Platform": "ios"})
    android = await client.get(
        "/api/v1/credits/packages", headers={"User-Agent": "okhttp/4.12.0"}
    )
    ios_ua = await client.get(
        "/api/v1/credits/packages", headers={"User-Agent": "dokilabs/12 CFNetwork/1568 Darwin/24.0.0"}
    )

    assert [(p["id"], p["store_product_id"]) for p in ios.json()["packages"]] == [
        (5, IOS_110),
        (6, None),
    ]
    assert [p["store_product_id"] for p in android.json()["packages"]] == [AND_110, None]
    assert ios_ua.json()["packages"][0]["store_product_id"] == IOS_110


async def test_packages_taken_off_sale_are_not_listed_even_when_mapped(client, db):
    await _seed(db, price=0)
    response = await client.get("/api/v1/credits/packages", headers={"X-Client-Platform": "ios"})
    assert response.json() == {"packages": [], "free_access": False}


async def test_apple_status_reports_configuration_and_member_bound_token(client, db, monkeypatch):
    await _seed(db, mids=(1, 2))
    monkeypatch.setattr(get_settings(), "apple_iap_bundle_id", "com.dokilabs.dokilabs")
    monkeypatch.setattr(get_settings(), "apple_iap_app_apple_id", "6804397157")
    monkeypatch.setattr(get_settings(), "apple_iap_environment", "Production")
    one = await client.get("/api/v1/payments/iap/apple/status", headers=_auth(1))
    two = await client.get("/api/v1/payments/iap/apple/status", headers=_auth(2))
    assert one.status_code == 200
    assert one.headers["cache-control"] == "no-store"
    assert one.json() == {"enabled": True, "configured": True,
                          "app_account_token": str(account_token_for(1))}
    assert one.json()["app_account_token"] != two.json()["app_account_token"]
    await set_app_setting(db, "payment.iap_enabled", "false")
    monkeypatch.setattr(get_settings(), "apple_iap_bundle_id", "")
    stopped = await client.get("/api/v1/payments/iap/apple/status", headers=_auth(1))
    assert stopped.json()["enabled"] is False
    assert stopped.json()["configured"] is False


async def test_apple_guest_cannot_load_purchase_status_or_receive_credits(client, db, apple):
    db.add(Member(id=1, status="guest"))
    await db.commit()
    status = await client.get("/api/v1/payments/iap/apple/status", headers=_auth(1))
    purchase = await client.post("/api/v1/payments/iap/apple",
                                 json={"signed_transaction": "unused"}, headers=_auth(1))
    assert status.status_code == purchase.status_code == 403
    assert purchase.json()["detail"]["code"] == "IAP_MEMBER_REQUIRED"


async def test_apple_signed_account_cannot_be_delivered_to_another_member(client, db, apple):
    await _seed(db, mids=(1, 2))
    apple.transactions["bound"] = _apple_tx(app_account_token=account_token_for(1))
    wrong = await client.post("/api/v1/payments/iap/apple",
                              json={"signed_transaction": "bound"}, headers=_auth(2))
    assert wrong.status_code == 409
    assert wrong.json()["detail"]["code"] == "PURCHASE_ACCOUNT_MISMATCH"
    assert await get_balance(db, 1) == await get_balance(db, 2) == (0, 0, 0)
    correct = await client.post("/api/v1/payments/iap/apple",
                                json={"signed_transaction": "bound"}, headers=_auth(1))
    assert correct.status_code == 200
    assert correct.json()["credits_granted"] == 110


async def test_apple_already_granted_transaction_can_finish_after_sales_stop(client, db, apple):
    await _seed(db)
    apple.transactions["bound"] = _apple_tx(app_account_token=account_token_for(1))
    first = await client.post("/api/v1/payments/iap/apple",
                              json={"signed_transaction": "bound"}, headers=_auth(1))
    assert first.status_code == 200
    await set_app_setting(db, "payment.iap_enabled", "false")
    replay = await client.post("/api/v1/payments/iap/apple",
                               json={"signed_transaction": "bound"}, headers=_auth(1))
    assert replay.json() == {"status": "already_granted", "credits_granted": 110, "balance": 110}


async def test_google_expiry_is_preserved_when_apple_expiry_is_removed(client, db, google):
    await _seed(db)
    google.purchases[(AND_110, "expiry-token")] = {"purchaseState": 0, "orderId": "GPA.expiry"}
    response = await client.post("/api/v1/payments/iap/google",
                                 json={"product_id": AND_110, "purchase_token": "expiry-token"}, headers=_auth(1))
    assert response.status_code == 200
    paid = list(await db.scalars(select(CreditLot).where(CreditLot.credit_type == "paid")))
    assert len(paid) == 1 and paid[0].expires_at is not None


async def test_apple_transaction_without_consumable_type_is_refused(client, db, apple):
    await _seed(db)
    apple.transactions["missing-type"] = _apple_tx(transaction_type=None)
    response = await client.post("/api/v1/payments/iap/apple",
                                 json={"signed_transaction": "missing-type"}, headers=_auth(1))
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "INVALID_PURCHASE"


# ── 지급 입구 규칙은 두 스토어가 같다 (2026-10-29, 구조 점검 F03 ①②③) ──────────


def _android_account(member_id: int) -> str:
    """AND 가 `setObfuscatedAccountId` 에 싣는 값(`PlayBillingManager.kt`)과 같은 식."""
    return hashlib.sha256(f"doki-member:{member_id}".encode()).hexdigest()


async def test_google_purchase_signed_for_another_member_is_kept_for_the_owner(client, db, google):
    """A 가 산 뒤 응답을 잃고 B 로 로그인하면, 복구가 보낸 그 구매를 B 에게 주지 않는다."""
    await _seed(db, mids=(1, 2))
    google.purchases[(AND_110, "tok-a")] = {
        **_google_purchase(),
        "obfuscatedExternalAccountId": _android_account(1),
    }
    body = {"product_id": AND_110, "purchase_token": "tok-a"}

    wrong = await client.post("/api/v1/payments/iap/google", json=body, headers=_auth(2))
    owner = await client.post("/api/v1/payments/iap/google", json=body, headers=_auth(1))

    assert (wrong.status_code, wrong.json()["detail"]["code"]) == (409, "PURCHASE_ACCOUNT_MISMATCH")
    assert owner.json() == {"status": "granted", "credits_granted": 110, "balance": 110}
    assert (await get_balance(db, 2))[0] == 0


async def test_google_guest_cannot_receive_credits(client, db, google):
    db.add(Member(id=1, status="guest"))
    db.add(CreditPackage(id=5, paid_credit=100, bonus_credit=10, price=1000))
    await db.commit()
    google.purchases[(AND_110, "tok-guest")] = _google_purchase()

    response = await client.post(
        "/api/v1/payments/iap/google",
        json={"product_id": AND_110, "purchase_token": "tok-guest"},
        headers=_auth(1),
    )

    assert (response.status_code, response.json()["detail"]["code"]) == (403, "IAP_MEMBER_REQUIRED")
    assert google.calls == []
    assert (await get_balance(db, 1))[0] == 0


async def test_google_already_granted_token_can_be_consumed_after_sales_stop(client, db, google):
    """판매를 멈춰도 이미 지급한 토큰은 200 이어야 앱이 소비한다 — 못 하면 3일 뒤 자동 환불."""
    await _seed(db)
    google.purchases[(AND_110, "tok-1")] = _google_purchase()
    body = {"product_id": AND_110, "purchase_token": "tok-1"}
    first = await client.post("/api/v1/payments/iap/google", json=body, headers=_auth(1))
    assert first.status_code == 200
    await set_app_setting(db, "payment.iap_enabled", "false")

    replay = await client.post("/api/v1/payments/iap/google", json=body, headers=_auth(1))

    assert replay.json() == {"status": "already_granted", "credits_granted": 110, "balance": 110}


# ── 만료 설정을 못 읽으면 구글 구매를 지급하지 않는다 (2026-10-30 F01 ⑨ 같은 원인) ──


@pytest.mark.parametrize(
    ("key", "bad"), [("credit.paid_expire_months", None), ("credit.bonus_expire_days", "-1")]
)
async def test_google_purchase_is_not_granted_when_credit_expiry_is_unavailable(
    client, db, google, key, bad
):
    """적립할 기한을 모르면 지급 행도 크레딧도 남기지 않는다. 앱은 이유가 담긴 503 을 받고,
    소비되지 않은 구매는 설정이 돌아온 뒤 다시 보내면 지급된다."""
    from tests.app_settings_seed import delete_app_setting

    await _seed(db)
    google.purchases[(AND_110, "tok-1")] = _google_purchase(purchase_type=0)
    body = {"product_id": AND_110, "purchase_token": "tok-1"}
    if bad is None:
        await delete_app_setting(db, key)
    else:
        await set_app_setting(db, key, bad)

    response = await client.post("/api/v1/payments/iap/google", json=body, headers=_auth(1))

    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "CREDIT_GRANT_UNAVAILABLE"
    assert await db.scalar(select(Payment).where(Payment.provider == PROVIDER_GOOGLE)) is None
    assert (await get_balance(db, 1))[0] == 0


# ── 애플 알림 콜백 규칙(ADR-0035 X10) ─────────────────────────────


async def test_apple_notification_permanent_failure_is_unprocessed_and_accepted(
    client, db, apple, monkeypatch
):
    """서명을 통과한 뒤 다시 받아도 같은 실패는 「처리 못 한 알림」 + 200."""
    from sqlalchemy import select

    from app.api.routes import payments_iap
    from app.models.credit.unprocessed_callback import UnprocessedCallback
    from app.services.payment.iap.errors import IapUnknownProduct

    async def refuse(*args, **kwargs):
        raise IapUnknownProduct("등록되지 않은 상품입니다.")

    monkeypatch.setattr(payments_iap, "revoke_store_purchase", refuse)
    body = _refund(apple, _apple_tx(revoked=True))

    response = await client.post("/api/v1/payments/iap/apple/notifications", json=body)

    assert response.status_code == 200
    [row] = list(await db.scalars(select(UnprocessedCallback)))
    assert (row.source, row.error_code, row.event_type) == ("apple", "UNKNOWN_PRODUCT", "REFUND")


async def test_apple_notification_with_bad_signature_is_400(client, db, apple):
    response = await client.post(
        "/api/v1/payments/iap/apple/notifications", json={"signedPayload": "forged"}
    )
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "INVALID_PURCHASE"
