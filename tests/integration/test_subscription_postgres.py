"""실제 잠금/DDL 검증. 명시한 localhost 테스트 DB의 임의 스키마만 만들고 지운다."""
import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path
from runpy import run_path
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select, text, func
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.config import get_settings
from app.db.base import Base
from app.models.credit.payment import Payment
from app.models.credit.subscription import SubscriptionPeriod
from app.models.member.member import Member
from app.services.payment.iap.errors import IapMemberRequired
from app.services.credit import get_balance
from app.services.credit.call_allowance import reserve_message
from app.services.payment.iap.subscriptions import sync_subscription, void_subscription_order
from scripts.seed_subscription_catalog import seed_catalog
from tests.app_settings_seed import seed_app_settings
from tests.routes.test_call_credit import _seed
from tests.services.test_google_subscriptions import Store

NEW_TABLES = {"member_call_allowance", "call_allowance_debit", "call_credit_consent", "message_allowance_debit",
              "subscription_plan", "subscription_account", "google_subscription", "subscription_period",
              "subscription_voided_order", "subscription_terms_acceptance"}


@pytest_asyncio.fixture
async def pg(monkeypatch):
    raw = os.getenv("SUBSCRIPTION_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("set explicit local SUBSCRIPTION_TEST_DATABASE_URL")
    url = make_url(raw)
    assert url.drivername == "postgresql+asyncpg" and url.host in {"localhost", "127.0.0.1"}
    assert url.database == "postgres" and url.username == "ping_subscription_test", "dedicated test cluster only"
    schema = "subscription_test_" + uuid4().hex
    admin = create_async_engine(url)
    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema, "lock_timeout": "5000"}})
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda sync: Base.metadata.create_all(sync, tables=[t for t in Base.metadata.sorted_tables if t.name not in NEW_TABLES]))
        async with factory() as db:
            await seed_app_settings(db)
            await db.commit()
            await _seed(db, stage=3, credits=100)
        async with engine.begin() as conn:
            def migrate(sync):
                with Operations.context(MigrationContext.configure(sync)):
                    root = Path(__file__).parents[2] / "alembic/versions"
                    for file in ("178_subscription_call_allowance.py", "179_google_subscriptions.py"):
                        run_path(str(root / file))["upgrade"]()
            await conn.run_sync(migrate)
        async with factory() as db:
            assert await db.scalar(text("SELECT count(*) FROM subscription_plan")) == 0
            await seed_catalog(db, execute=True)
            await db.commit()
        monkeypatch.setattr(get_settings(), "subscription_allowance_enabled", True)
        yield factory
    finally:
        await engine.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()


async def test_rollout_does_not_change_existing_money_and_new_plans_are_off(pg):
    async with pg() as db:
        assert (await get_balance(db, 1))[0] == 100
        assert await db.scalar(text("SELECT count(*) FROM subscription_plan")) == 3
        assert await db.scalar(text("SELECT count(*) FROM subscription_plan WHERE sales_enabled")) == 0
        assert await db.scalar(text("SELECT count(*) FROM subscription_terms_acceptance")) == 0


async def test_concurrent_purchase_renewal_and_refund_are_idempotent(pg):
    store = Store()
    async def sync():
        async with pg() as db:
            return await sync_subscription(db, store, purchase_token="purchase-1", member_id=1)
    results = await asyncio.gather(*[sync() for _ in range(4)])
    assert sum(row["credits_granted"] for row in results) == 300
    store.body["lineItems"][0]["latestSuccessfulOrderId"] = "GPA.test..1"
    results = await asyncio.gather(*[sync() for _ in range(4)])
    assert sum(row["credits_granted"] for row in results) == 300
    async def refund():
        async with pg() as db:
            await void_subscription_order(db, purchase_token="purchase-1", order_id="GPA.test..0")
    await asyncio.gather(refund(), refund(), sync())
    async with pg() as db:
        assert (await get_balance(db, 1))[0] == 400
        assert await db.scalar(select(func.count()).select_from(Payment)) == 2
        assert await db.scalar(select(func.count()).select_from(SubscriptionPeriod)) == 2


@pytest.mark.parametrize("environment", ["Test", "Production"])
async def test_app_rtdn_ack_conflict_and_restore_grant_one_order_once(pg, environment):
    """지급 커밋 뒤 앱 ACK가 대기하는 사이 RTDN이 ACK를 먼저 끝내는 실제 연결 경합."""
    import httpx
    from copy import deepcopy
    from app.models.credit.credit_history import CreditHistory
    from app.services.payment.iap.google import GooglePlayClient
    from tests.services.test_google_play_iap_client import StaticToken

    first_ack = asyncio.Event()
    other_ack = asyncio.Event()
    store = Store()
    if environment == "Production":
        store.body.pop("testPurchase")
    calls = 0
    async def handler(request):
        nonlocal calls
        if request.method == "GET":
            return httpx.Response(200, json=deepcopy(store.body))
        calls += 1
        if calls == 1:
            first_ack.set()
            await asyncio.wait_for(other_ack.wait(), 5)
            return httpx.Response(409)
        store.body["acknowledgementState"] = "ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED"
        other_ack.set()
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        google = GooglePlayClient(package_name="com.dokilabs.android", token_source=StaticToken(), http=http)
        store.acknowledge_subscription = google.acknowledge_subscription
        async def sync(member_id):
            async with pg() as db:
                return await sync_subscription(db, store, purchase_token="purchase-1", member_id=member_id)
        first = asyncio.create_task(sync(1))
        try:
            await asyncio.wait_for(first_ack.wait(), 5)
            second = await sync(None)  # RTDN은 최초 앱 지급으로 저장된 당사자를 찾는다.
            result = await first
        finally:
            other_ack.set()
            if not first.done():
                first.cancel()
                await asyncio.gather(first, return_exceptions=True)
        assert result["credits_granted"] == 300
        assert second["credits_granted"] == 0
        for _ in range(3):
            assert (await sync(1))["credits_granted"] == 0
        async with pg() as db:
            assert (await get_balance(db, 1))[0] == 400
            assert await db.scalar(select(func.count()).select_from(Payment)) == 1
            assert await db.scalar(select(func.count()).select_from(SubscriptionPeriod)) == 1
            assert await db.scalar(select(func.count()).select_from(CreditHistory).where(
                CreditHistory.reference_type == "payment")) == 1
            assert (await db.scalar(select(Payment))).store_environment == environment


async def test_concurrent_texts_cannot_exceed_daily_quota(pg):
    async with pg() as db:
        await sync_subscription(db, Store(), purchase_token="purchase-1", member_id=1)
    async def reserve(i):
        async with pg() as db:
            result = await reserve_message(db, member_id=1, key=f"test-message:{i}", now=datetime.now(timezone.utc))
            await db.commit()
            return result
    results = await asyncio.gather(*[reserve(i) for i in range(20)])
    assert sum(results) == 10
    async with pg() as db:
        assert (await get_balance(db, 1))[0] == 400


async def test_withdrawal_during_store_lookup_prevents_grant(pg):
    class WithdrawDuringLookup(Store):
        async def get_order(self, order):
            async with pg() as db:
                member = await db.get(Member, 1)
                member.status = "deleted"
                await db.commit()
            return await super().get_order(order)

    async with pg() as db:
        with pytest.raises(IapMemberRequired):
            await sync_subscription(db, WithdrawDuringLookup(), purchase_token="purchase-1", member_id=1)
        await db.rollback()
        assert await db.scalar(select(func.count()).select_from(Payment)) == 0
        assert (await get_balance(db, 1))[0] == 100


async def test_catalog_provisioning_is_repeatable_and_never_rewrites_existing_plans(pg):
    from app.models.credit.subscription import SubscriptionPlan
    async with pg() as db:
        before = (await db.execute(text("SELECT id, paid_credit, bonus_credit, price, offer_code FROM credit_package ORDER BY id"))).all()
        assert all(action.startswith("KEEP") for action in await seed_catalog(db, execute=True))
        await db.commit()
        after = (await db.execute(text("SELECT id, paid_credit, bonus_credit, price, offer_code FROM credit_package ORDER BY id"))).all()
        assert after == before
        plan = await db.get(SubscriptionPlan, "ping_daily")
        plan.daily_messages = 11
        await db.commit()
        with pytest.raises(RuntimeError, match="existing configuration differs"):
            await seed_catalog(db, execute=True)
        await db.rollback()
        assert (await db.get(SubscriptionPlan, "ping_daily")).daily_messages == 11
        assert (await get_balance(db, 1))[0] == 100
