from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.config import get_settings
from app.models.credit.call_allowance import MemberCallAllowance
from app.models.credit.credit_package import CreditPackage
from app.models.credit.payment import Payment, PAYMENT_CANCELLED, PAYMENT_PAID
from app.models.credit.credit_history import CreditHistory
from app.models.credit.subscription import SubscriptionPlan, GoogleSubscription, SubscriptionAccount, SubscriptionPeriod, SubscriptionVoidedOrder
from app.services.credit import get_balance, grant_credits
from app.services.credit.ledger import spend_credits, restore_spend
from app.services.payment.iap.errors import IapPurchaseAccountMismatch, IapPurchasePending, IapStoreUnavailable
from app.services.payment.iap.google import account_id_for
from app.services.payment.iap.subscriptions import sync_subscription, void_subscription_order, order_key
from tests.routes.test_call_credit import _seed, _auth


class Store:
    def __init__(self):
        self.now = datetime.now(timezone.utc)
        self.body = {
            "subscriptionState": "SUBSCRIPTION_STATE_ACTIVE", "startTime": (self.now - timedelta(minutes=1)).isoformat(),
            "lineItems": [{"productId": "ping_daily", "expiryTime": (self.now + timedelta(days=30)).isoformat(),
                           "latestSuccessfulOrderId": "GPA.test..0", "autoRenewingPlan": {"autoRenewEnabled": True},
                           "offerDetails": {"basePlanId": "monthly"}}],
            "externalAccountIdentifiers": {"obfuscatedExternalAccountId": account_id_for(1)},
            "acknowledgementState": "ACKNOWLEDGEMENT_STATE_PENDING", "testPurchase": {},
        }
        self.order_state = "PROCESSED"
        self.acks = 0
        self.fail_ack = False
        self.voided = []
        self.voided_since = None

    async def get_subscription(self, token):
        return deepcopy(self.body)

    async def get_order(self, order):
        return {"orderId": order, "purchaseToken": "purchase-1", "state": self.order_state,
                "createTime": self.now.isoformat(), "total": {"currencyCode": "KRW", "units": "5900"}}

    async def acknowledge_subscription(self, product, token):
        self.acks += 1
        if self.fail_ack:
            raise IapStoreUnavailable("ack unavailable")
        self.body["acknowledgementState"] = "ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED"

    async def list_voided_purchases(self, *, start_time):
        self.voided_since = start_time
        return deepcopy(self.voided)


@pytest.fixture(autouse=True)
def feature(monkeypatch):
    monkeypatch.setattr(get_settings(), "subscription_allowance_enabled", True)


async def seed(db):
    await _seed(db, stage=3, credits=100)
    from app.models.terms.terms_document import TermsDocument
    db.add(TermsDocument(id=990, doc_key="subscription_terms", version=1, consent_version=3,
        title="구독 조건", body="테스트 구독 조건", is_required=False, effective_at=datetime.now().date()))
    db.add(CreditPackage(id=990, paid_credit=300, bonus_credit=0, price=0, offer_code="ping_daily"))
    await db.flush()
    db.add(SubscriptionPlan(product_id="ping_daily", title="PING Daily", base_plan_id="monthly",
                            daily_messages=10, daily_seconds=180, credit_package_id=990, sales_enabled=False))
    await db.commit()


async def sync(db, store):
    return await sync_subscription(db, store, purchase_token="purchase-1", member_id=1)


async def balance(db):
    return (await get_balance(db, 1))[0]


async def test_verified_purchase_has_exact_money_and_separate_quota_once(db):
    await seed(db)
    store = Store()
    assert (await sync(db, store))["credits_granted"] == 300
    assert (await sync(db, store))["credits_granted"] == 0
    assert await balance(db) == 400
    assert store.acks == 1
    payment = await db.scalar(select(Payment))
    assert payment.amount == 5900 and payment.currency == "KRW"
    assert payment.store_environment == "Test"
    allowance = await db.get(MemberCallAllowance, 1)
    assert allowance.daily_seconds == 180 and allowance.daily_messages == 10
    assert await db.scalar(select(func.count()).select_from(Payment)) == 1


async def test_ack_failure_retries_without_duplicate_grant(db):
    await seed(db)
    store = Store()
    store.fail_ack = True
    with pytest.raises(IapStoreUnavailable):
        await sync(db, store)
    assert await balance(db) == 400
    store.fail_ack = False
    await sync(db, store)
    assert await balance(db) == 400 and store.acks == 2


async def test_renewal_grants_once_and_old_refund_does_not_revoke_current_period(db):
    await seed(db)
    store = Store()
    await sync(db, store)
    store.body["lineItems"][0]["latestSuccessfulOrderId"] = "GPA.test..1"
    store.body["lineItems"][0]["expiryTime"] = (store.now + timedelta(days=60)).isoformat()
    await sync(db, store)
    await sync(db, store)
    assert await balance(db) == 700
    await void_subscription_order(db, purchase_token="purchase-1", order_id="GPA.test..0")
    assert await balance(db) == 400
    assert (await db.get(MemberCallAllowance, 1)).revoked_at is None
    await sync(db, store)
    assert await balance(db) == 400


@pytest.mark.parametrize("state,active", [("CANCELED", True), ("IN_GRACE_PERIOD", True), ("ON_HOLD", False), ("PAUSED", False), ("EXPIRED", False)])
async def test_cancel_grace_hold_and_expiry_access(db, state, active):
    await seed(db)
    store = Store()
    await sync(db, store)
    store.body["subscriptionState"] = "SUBSCRIPTION_STATE_" + state
    await sync(db, store)
    assert ((await db.get(MemberCallAllowance, 1)).revoked_at is None) is active
    assert await balance(db) == 400


async def test_missing_or_wrong_account_is_never_claimed(db):
    await seed(db)
    store = Store()
    for account in ("", account_id_for(2)):
        store.body["externalAccountIdentifiers"]["obfuscatedExternalAccountId"] = account
        with pytest.raises(IapPurchaseAccountMismatch):
            await sync(db, store)
        await db.rollback()
    assert await db.scalar(select(func.count()).select_from(Payment)) == 0


async def test_pending_payment_never_grants_or_acknowledges(db):
    await seed(db)
    store = Store()
    store.body["subscriptionState"] = "SUBSCRIPTION_STATE_PENDING"
    with pytest.raises(IapPurchasePending):
        await sync(db, store)
    assert await balance(db) == 100 and store.acks == 0


async def test_refund_before_client_grant_blocks_that_order_but_not_next_renewal(db):
    await seed(db)
    store = Store()
    await void_subscription_order(db, purchase_token="purchase-1", order_id="GPA.test..0")
    await sync(db, store)
    assert await balance(db) == 100
    assert await db.get(MemberCallAllowance, 1) is None
    assert store.acks == 0
    store.body["lineItems"][0]["latestSuccessfulOrderId"] = "GPA.test..1"
    await sync(db, store)
    assert await balance(db) == 400


async def test_refund_only_takes_its_own_lots_and_failed_turn_cannot_restore_revoked_lot(db):
    await seed(db)
    store = Store()
    await sync(db, store)
    charged, _, _ = await spend_credits(db, member_id=1, amount=350, reason="test", reference_type="chat_message")
    await grant_credits(db, member_id=1, paid=400, bonus=0, reason="another purchase")
    await db.commit()
    await void_subscription_order(db, purchase_token="purchase-1", order_id="GPA.test..0")
    assert await balance(db) == 450
    # 만료가 있는 구독300부터 소비됐다. 기존 구매의50만 복구하고 구독300은 부활하지 않는다.
    assert await restore_spend(db, charge=charged, refund_key="test:restore", reason="failed") == 50
    await db.commit()
    assert await balance(db) == 500
    await void_subscription_order(db, purchase_token="purchase-1", order_id="GPA.test..0")
    assert await balance(db) == 500


async def test_prepared_account_receives_rtdn_without_app_verify(db):
    await seed(db)
    db.add(SubscriptionAccount(party_id=1, account_id=account_id_for(1)))
    await db.commit()
    result = await sync_subscription(db, Store(), purchase_token="purchase-1")
    assert result["credits_granted"] == 300


async def test_rtdn_does_not_ack_or_grant_to_withdrawn_member(db):
    from app.models.member.member import Member
    await seed(db)
    db.add(SubscriptionAccount(party_id=1, account_id=account_id_for(1)))
    (await db.get(Member, 1)).status = "deleted"
    await db.commit()
    store = Store()
    result = await sync_subscription(db, store, purchase_token="purchase-1")
    assert result["credits_granted"] == 0 and store.acks == 0
    assert await db.get(MemberCallAllowance, 1) is None
    assert await balance(db) == 100


async def test_catalog_disabled_for_old_clients_and_prepare_honors_sales_flag(client, db, monkeypatch):
    await seed(db)
    assert (await client.get('/api/v1/subscriptions/catalog', headers=_auth())).json()["plans"] == []
    assert (await client.post('/api/v1/subscriptions/google/prepare', headers=_auth(), json={"product_id":"ping_daily", "terms_document_id":990})).status_code == 409
    plan = await db.get(SubscriptionPlan, "ping_daily")
    plan.sales_enabled = True
    await db.commit()
    prepared = await client.post('/api/v1/subscriptions/google/prepare', headers=_auth(), json={"product_id":"ping_daily", "terms_document_id":990})
    assert prepared.status_code == 200, prepared.text
    assert prepared.json()["account_id"] == account_id_for(1)
    from app.models.credit.subscription import SubscriptionTermsAcceptance
    acceptance = await db.scalar(select(SubscriptionTermsAcceptance))
    assert acceptance.party_id == 1 and acceptance.terms_document_id == 990
    assert acceptance.product_id == "ping_daily"
    monkeypatch.setattr(get_settings(), "subscription_allowance_enabled", False)
    assert (await client.get('/api/v1/subscriptions/catalog', headers=_auth())).json() == {"plans":[], "enabled":False}


@pytest.mark.parametrize("document_state", ["missing", "other_document", "future", "retired", "superseded"])
async def test_prepare_rejects_unavailable_or_stale_subscription_terms(client, db, document_state):
    from app.models.terms.terms_document import TermsDocument
    from app.models.credit.subscription import SubscriptionTermsAcceptance
    await seed(db)
    (await db.get(SubscriptionPlan, "ping_daily")).sales_enabled = True
    document = await db.get(TermsDocument, 990)
    document_id = 990
    if document_state == "missing":
        document_id = 999
    elif document_state == "other_document":
        document.doc_key = "payment_terms"
    elif document_state == "future":
        document.effective_at = datetime.now().date() + timedelta(days=1)
    elif document_state == "retired":
        document.retired_at = datetime.now().date()
    else:
        db.add(TermsDocument(id=991, doc_key="subscription_terms", version=2, consent_version=3,
            title="새 구독 조건", body="새 조건", is_required=False, effective_at=datetime.now().date()))
    await db.commit()
    response = await client.post('/api/v1/subscriptions/google/prepare', headers=_auth(),
        json={"product_id": "ping_daily", "terms_document_id": document_id})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == (
        "SUBSCRIPTION_TERMS_CHANGED" if document_state == "superseded" else "SUBSCRIPTION_TERMS_REQUIRED")
    assert await db.scalar(select(func.count()).select_from(SubscriptionTermsAcceptance)) == 0
    assert await db.get(SubscriptionAccount, 1) is None


async def test_rtdn_purchase_then_full_refund_routes_to_subscription_ledger(client, db, monkeypatch):
    from app.api.routes import payments_iap
    from tests.routes.test_payments_iap_api import _rtdn
    await seed(db)
    db.add(SubscriptionAccount(party_id=1, account_id=account_id_for(1)))
    await db.commit()
    store = Store()
    monkeypatch.setattr(payments_iap, "get_google_play_client", lambda: store)
    monkeypatch.setattr(get_settings(), "google_rtdn_token", "subscription-test-secret")
    monkeypatch.setattr(get_settings(), "google_play_package_name", "com.dokilabs.android")
    path = "/api/v1/payments/iap/google/rtdn?token=subscription-test-secret"
    payload = {"packageName": "com.dokilabs.android", "subscriptionNotification": {"purchaseToken": "purchase-1", "notificationType": 4}}
    assert (await client.post(path, json=_rtdn(payload))).status_code == 200
    assert (await get_balance(db, 1))[0] == 400
    payload.pop("subscriptionNotification")
    payload["voidedPurchaseNotification"] = {"purchaseToken": "purchase-1", "orderId": "GPA.test..0", "productType": 1, "refundType": 1}
    for _ in range(2):
        assert (await client.post(path, json=_rtdn(payload))).status_code == 200
    assert (await get_balance(db, 1))[0] == 100
    assert (await db.get(MemberCallAllowance, 1)).revoked_at is not None


async def test_sales_switch_off_still_collects_refund_and_closes_only_sale_entrances(client, db, monkeypatch):
    """판매 입구 스위치를 내려도 결제된 구독의 환불은 회수한다. 닫히는 것은 목록·준비뿐이다(F28 4절 ①)."""
    from app.api.routes import payments_iap
    from tests.routes.test_payments_iap_api import _rtdn
    await seed(db)
    db.add(SubscriptionAccount(party_id=1, account_id=account_id_for(1)))
    (await db.get(SubscriptionPlan, "ping_daily")).sales_enabled = True
    await db.commit()
    store = Store()
    monkeypatch.setattr(payments_iap, "get_google_play_client", lambda: store)
    monkeypatch.setattr(get_settings(), "google_rtdn_token", "subscription-test-secret")
    monkeypatch.setattr(get_settings(), "google_play_package_name", "com.dokilabs.android")
    path = "/api/v1/payments/iap/google/rtdn?token=subscription-test-secret"
    payload = {"packageName": "com.dokilabs.android", "subscriptionNotification": {"purchaseToken": "purchase-1", "notificationType": 4}}
    assert (await client.post(path, json=_rtdn(payload))).status_code == 200
    assert (await get_balance(db, 1))[0] == 400

    monkeypatch.setattr(get_settings(), "subscription_allowance_enabled", False)
    assert (await client.get('/api/v1/subscriptions/catalog', headers=_auth())).json()["plans"] == []
    prepared = await client.post('/api/v1/subscriptions/google/prepare', headers=_auth(), json={"product_id": "ping_daily", "terms_document_id": 990})
    assert prepared.status_code == 404
    status = await client.get('/api/v1/subscriptions/me', headers=_auth())
    assert status.status_code == 200 and status.json()["active"] is True

    payload.pop("subscriptionNotification")
    payload["voidedPurchaseNotification"] = {"purchaseToken": "purchase-1", "orderId": "GPA.test..0", "productType": 1, "refundType": 1}
    assert (await client.post(path, json=_rtdn(payload))).status_code == 200
    assert (await get_balance(db, 1))[0] == 100
    assert (await db.get(MemberCallAllowance, 1)).revoked_at is not None


async def test_subscription_packages_are_not_one_time_sale_items(db):
    from app.services.credit.service import list_packages, list_offer_packages
    await seed(db)
    assert 990 not in [p.id for p in await list_packages(db)]
    assert await list_offer_packages(db, "ping_daily") == []


async def test_reconciliation_only_scans_due_non_superseded_tokens(db):
    from app.services.payment.iap.subscription_reconcile import due_subscriptions
    await seed(db)
    await sync_subscription(db, Store(), purchase_token="purchase-1", member_id=1)
    now = datetime.now(timezone.utc)
    assert await due_subscriptions(db, now=now) == []
    sub = await db.scalar(select(GoogleSubscription))
    sub.checked_at = now - timedelta(hours=7)
    await db.commit()
    assert await due_subscriptions(db, now=now) == [sub.token_key]
    assert await due_subscriptions(db, now=now, after=sub.token_key) == []
    sub.superseded = True
    await db.commit()
    assert await due_subscriptions(db, now=now) == []


async def _seed_plus(db):
    db.add(CreditPackage(id=991, paid_credit=600, bonus_credit=0, price=0, offer_code="ping_plus"))
    await db.flush()
    db.add(SubscriptionPlan(product_id="ping_plus", title="PING Plus", base_plan_id="monthly",
                            daily_messages=25, daily_seconds=300, credit_package_id=991, sales_enabled=True))
    (await db.get(SubscriptionPlan, "ping_daily")).sales_enabled = True
    await db.commit()


async def test_subscriber_can_prepare_only_an_upgrade(client, db):
    await seed(db)
    await _seed_plus(db)
    await sync(db, Store())
    same = await client.post('/api/v1/subscriptions/google/prepare', headers=_auth(), json={"product_id": "ping_daily", "terms_document_id": 990})
    assert same.status_code == 409 and same.json()["detail"]["code"] == "SUBSCRIPTION_ALREADY_ACTIVE"
    up = await client.post('/api/v1/subscriptions/google/prepare', headers=_auth(), json={"product_id": "ping_plus", "terms_document_id": 990})
    assert up.status_code == 200, up.text
    assert up.json()["change"] == "upgrade"


async def test_subscriber_cannot_prepare_a_downgrade(client, db):
    await seed(db)
    await _seed_plus(db)
    store = Store()
    store.body["lineItems"][0]["productId"] = "ping_plus"
    await sync(db, store)
    down = await client.post('/api/v1/subscriptions/google/prepare', headers=_auth(), json={"product_id": "ping_daily", "terms_document_id": 990})
    assert down.status_code == 409 and down.json()["detail"]["code"] == "SUBSCRIPTION_ALREADY_ACTIVE"


async def test_upgrade_replacement_supersedes_old_token_and_grants_new_plan(db):
    await seed(db)
    await _seed_plus(db)
    await sync(db, Store())
    upgraded = Store()
    upgraded.body["lineItems"][0].update(productId="ping_plus", latestSuccessfulOrderId="GPA.test..1")
    upgraded.body["linkedPurchaseToken"] = "purchase-1"

    async def order(order_id):
        return {"orderId": order_id, "purchaseToken": "purchase-2", "state": "PROCESSED",
                "createTime": upgraded.now.isoformat(), "total": {"currencyCode": "KRW", "units": "9900"}}
    upgraded.get_order = order
    result = await sync_subscription(db, upgraded, purchase_token="purchase-2", member_id=1)
    assert result["credits_granted"] == 600
    from app.services.payment.iap.google import google_token_key
    assert (await db.get(GoogleSubscription, google_token_key("purchase-1"))).superseded is True
    allowance = await db.get(MemberCallAllowance, 1)
    assert allowance.plan_code == "ping_plus" and allowance.daily_seconds == 300 and allowance.daily_messages == 25
    assert await balance(db) == 100 + 300 + 600


async def _renewed(db):
    """두 달째 갱신까지 받은 구독: 주문 ..0(지난 달)·..1(이번 달), 잔액 100 + 300 + 300."""
    await seed(db)
    store = Store()
    await sync(db, store)
    store.body["lineItems"][0]["latestSuccessfulOrderId"] = "GPA.test..1"
    store.body["lineItems"][0]["expiryTime"] = (store.now + timedelta(days=60)).isoformat()
    await sync(db, store)
    assert await balance(db) == 700
    return store


async def _payment_status(db, order_id):
    return await db.scalar(select(Payment.status).where(Payment.store_order_id == order_id))


async def _refund_rows(db):
    return await db.scalar(select(func.count()).select_from(CreditHistory).where(CreditHistory.reference_type == "payment_cancel"))


async def test_lost_refund_of_past_order_is_recovered_from_google_voided_list(db, db_session_factory):
    from app.services.payment.iap.subscription_reconcile import SubscriptionReconcileWorker
    store = await _renewed(db)
    # 지난 달 주문 ..0 의 환불 RTDN 을 잃었다. 최신 주문만 보는 재조회로는 찾지 못한다.
    store.voided = [{"purchaseToken": "purchase-1", "orderId": "GPA.test..0"}]
    await sync(db, store)
    assert await balance(db) == 700

    worker = SubscriptionReconcileWorker(db_session_factory, lambda: store)
    await worker.recover_voided()
    db.expire_all()
    assert await balance(db) == 400
    assert await _payment_status(db, "GPA.test..0") == PAYMENT_CANCELLED
    assert await _payment_status(db, "GPA.test..1") == PAYMENT_PAID
    allowance = await db.get(MemberCallAllowance, 1)
    assert allowance.revoked_at is None and allowance.period_reference == order_key("GPA.test..1")
    assert await _refund_rows(db) == 1
    assert store.voided_since <= datetime.now(timezone.utc) - timedelta(days=29)

    # 같은 환불이 목록에 다시 나오거나 늦은 RTDN 으로 와도 한 번만 회수한다.
    await worker.recover_voided()
    await void_subscription_order(db, purchase_token="purchase-1", order_id="GPA.test..0")
    db.expire_all()
    assert await balance(db) == 400
    assert await _refund_rows(db) == 1


async def test_voided_list_refund_of_current_order_ends_the_allowance(db, db_session_factory):
    from app.services.payment.iap.subscription_reconcile import SubscriptionReconcileWorker
    store = await _renewed(db)
    store.voided = [{"purchaseToken": "purchase-1", "orderId": "GPA.test..1"}]
    await SubscriptionReconcileWorker(db_session_factory, lambda: store).recover_voided()
    db.expire_all()
    assert await balance(db) == 400
    assert await _payment_status(db, "GPA.test..1") == PAYMENT_CANCELLED
    assert (await db.get(MemberCallAllowance, 1)).revoked_at is not None


async def test_voided_list_recovers_an_upgraded_away_token_and_skips_unknown_or_broken_entries(db, db_session_factory):
    from app.services.payment.iap.subscription_reconcile import SubscriptionReconcileWorker
    await test_upgrade_replacement_supersedes_old_token_and_grants_new_plan(db)
    store = Store()
    store.voided = [
        {"purchaseToken": "one-time-token", "orderId": "GPA.single"},  # 단품·모르는 토큰
        {"purchaseToken": "purchase-1"},                                 # 주문 없음
        {"purchaseToken": "purchase-2", "orderId": "GPA.test..0"},     # 다른 구독의 주문
        {"purchaseToken": "purchase-1", "orderId": "GPA.test..0"},     # 교체된 옛 토큰의 주문
    ]
    await SubscriptionReconcileWorker(db_session_factory, lambda: store).recover_voided()
    db.expire_all()
    assert await balance(db) == 100 + 600
    assert await _payment_status(db, "GPA.test..0") == PAYMENT_CANCELLED
    assert await _payment_status(db, "GPA.test..1") == PAYMENT_PAID
    assert (await db.get(MemberCallAllowance, 1)).plan_code == "ping_plus"
    assert await db.scalar(select(func.count()).select_from(SubscriptionVoidedOrder)) == 1


# ── RTDN 콜백 규칙(ADR-0035 X10, F28 ③) ─────────────────────────────


async def _rtdn_route(client, db, monkeypatch, store):
    from app.api.routes import payments_iap
    from tests.routes.test_payments_iap_api import _rtdn

    await seed(db)
    db.add(SubscriptionAccount(party_id=1, account_id=account_id_for(1)))
    await db.commit()
    monkeypatch.setattr(payments_iap, "get_google_play_client", lambda: store)
    monkeypatch.setattr(get_settings(), "google_rtdn_token", "subscription-test-secret")
    monkeypatch.setattr(get_settings(), "google_play_package_name", "com.dokilabs.android")
    payload = {
        "packageName": "com.dokilabs.android",
        "subscriptionNotification": {"purchaseToken": "purchase-1", "notificationType": 4},
    }

    async def post():
        return await client.post(
            "/api/v1/payments/iap/google/rtdn?token=subscription-test-secret", json=_rtdn(payload)
        )

    return post


async def test_rtdn_permanent_failure_is_kept_as_unprocessed_and_accepted(client, db, monkeypatch):
    """등록 안 된 구독 상품은 다시 받아도 같다 — 4xx 대신 「처리 못 한 알림」 + 200."""
    from app.models.credit.unprocessed_callback import UnprocessedCallback

    store = Store()
    store.body["lineItems"][0]["productId"] = "not_a_plan"
    post = await _rtdn_route(client, db, monkeypatch, store)

    for _ in range(2):
        assert (await post()).status_code == 200

    [row] = list(await db.scalars(select(UnprocessedCallback)))
    assert (row.source, row.external_id, row.error_code, row.event_type) == (
        "google_rtdn",
        "1",
        "UNKNOWN_PRODUCT",
        "subscriptionNotification",
    )
    assert await db.scalar(select(func.count()).select_from(GoogleSubscription)) == 0


async def test_rtdn_store_failure_is_5xx_for_redelivery(client, db, monkeypatch):
    """스토어 조회 실패는 다시 받으면 달라질 수 있다 — 5xx, 행을 남기지 않는다."""
    from app.models.credit.unprocessed_callback import UnprocessedCallback

    store = Store()

    async def unavailable(token):
        raise IapStoreUnavailable("store down")

    store.get_subscription = unavailable
    post = await _rtdn_route(client, db, monkeypatch, store)

    response = await post()
    assert response.status_code == 502
    assert await db.scalar(select(func.count()).select_from(UnprocessedCallback)) == 0


async def test_rtdn_pending_payment_is_not_dropped(client, db, monkeypatch):
    """보류 결제는 끝나면 결과가 달라진다 — 409 그대로 돌려 재전송을 받는다."""
    from app.models.credit.unprocessed_callback import UnprocessedCallback

    store = Store()
    store.body["subscriptionState"] = "SUBSCRIPTION_STATE_PENDING"
    post = await _rtdn_route(client, db, monkeypatch, store)

    response = await post()
    assert response.status_code == 409
    assert response.json()["code"] == "PURCHASE_PENDING"
    assert await db.scalar(select(func.count()).select_from(UnprocessedCallback)) == 0
