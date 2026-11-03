"""RTDN 누락 시 유효 구독을 재조회한다. 기본 off, 제어 프로세스에서만 단일 요청씩 처리한다."""
import asyncio
import contextlib
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.config import get_settings
from app.models.credit.subscription import GoogleSubscription
from app.services.common.db_work_budget import db_work_session
from app.services.payment.iap.subscriptions import sync_subscription

logger = logging.getLogger(__name__)


async def due_subscriptions(db, *, now, after="", limit=50):
    # 만료 직후 갱신 알림이 빠진 경우도 복구한다. 키셋으로 실패 토큰 뒤의 회원도 진행한다.
    return list((await db.scalars(select(GoogleSubscription.token_key).where(
        GoogleSubscription.token_key > after,
        GoogleSubscription.superseded.is_(False),
        GoogleSubscription.expires_at > now - timedelta(days=60),
        GoogleSubscription.checked_at < now - timedelta(hours=6),
    ).order_by(GoogleSubscription.token_key).limit(limit))).all())


class SubscriptionReconcileWorker:
    def __init__(self, session_factory, client_factory):
        self.sessions, self.client_factory = session_factory, client_factory
        self.task = None

    def start(self):
        self.task = asyncio.create_task(self.run(), name="subscription-reconcile")

    async def stop(self):
        if self.task is not None:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
            self.task = None

    async def run(self):
        after = ""
        while True:
            if not get_settings().subscription_allowance_enabled:
                await asyncio.sleep(60)
                continue
            try:
                async with db_work_session("background", session_factory=self.sessions) as db:
                    keys = await due_subscriptions(db, now=datetime.now(timezone.utc), after=after)
                if not keys:
                    after = ""
                for key in keys:
                    after = key
                    try:
                        async with db_work_session("background", session_factory=self.sessions) as db:
                            row = await db.get(GoogleSubscription, key)
                            if row is not None:
                                await sync_subscription(db, self.client_factory(), purchase_token=row.purchase_token)
                    except Exception as exc:
                        # 토큰/주문 응답/개인 정보가 담길 수 있는 예외 원문을 로그에 남기지 않는다.
                        logger.warning("subscription.reconcile_failed key=%s type=%s", key, type(exc).__name__)
                    await asyncio.sleep(1)
            except Exception as exc:
                logger.warning("subscription.reconcile_scan_failed type=%s", type(exc).__name__)
            await asyncio.sleep(60)
