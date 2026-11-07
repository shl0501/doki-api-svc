"""RTDN 누락 시 유효 구독을 재조회한다. 역할이 `combined`·`control` 인 프로세스에서 토큰 하나씩 처리한다.

판매 입구 스위치와 상관없이 돈다 — 결제된 구독의 갱신·환불 누락을 스위치가 막으면 안 된다.
구독 행이 없으면 6시간 넘은 행 조회 한 번으로 끝난다.

재조회는 최신 주문만 본다. 지난 달 주문의 환불은 1시간마다 Google 환불 목록(최근 29일)을 읽어
회수한다(`recover_voided`)."""
import asyncio
import contextlib
import logging
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models.credit.subscription import GoogleSubscription
from app.services.common.db_work_budget import db_work_session
from app.services.payment.iap.errors import IapNotConfigured
from app.services.payment.iap.subscriptions import recover_voided_orders, sync_subscription

logger = logging.getLogger(__name__)

#: Google 은 30일보다 오래된 startTime 을 받지 않는다. 요청까지의 지연을 넉넉히 뺀다.
VOIDED_WINDOW = timedelta(days=29)
VOIDED_INTERVAL_SECONDS = 3600


async def due_subscriptions(db, *, now, after="", limit=50):
    # 만료 직후 갱신 알림이 빠진 경우도 복구한다. 키셋으로 실패 토큰 뒤의 회원도 진행한다.
    return list((await db.scalars(select(GoogleSubscription.token_key).where(
        GoogleSubscription.token_key > after,
        GoogleSubscription.superseded.is_(False),
        GoogleSubscription.expires_at > now - timedelta(days=60),
        GoogleSubscription.checked_at < now - timedelta(hours=6),
    ).order_by(GoogleSubscription.token_key).limit(limit))).all())


class SubscriptionReconcileWorker:
    def __init__(self, session_factory, client):
        # client 는 진입점이 만든 GooglePlayClient 다(ADR-0035 X3). 설정이 없으면 None 이고,
        # 그때 조회는 IapNotConfigured 로 실패해 한 바퀴의 경고만 남긴다.
        self.sessions, self._client = session_factory, client
        self.task = None
        self.voided_due = 0.0

    def client(self):
        if self._client is None:
            raise IapNotConfigured("구글 인앱결제가 설정되지 않았습니다.")
        return self._client

    def start(self):
        self.task = asyncio.create_task(self.run(), name="subscription-reconcile")

    async def stop(self):
        if self.task is not None:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
            self.task = None

    async def recover_voided(self):
        """잃은 구독 환불 RTDN 을 Google 환불 목록으로 회수한다. 조회는 DB 트랜잭션 밖에서 한다."""
        voided = await self.client().list_voided_purchases(start_time=datetime.now(timezone.utc) - VOIDED_WINDOW)
        if voided:
            async with db_work_session("background", session_factory=self.sessions) as db:
                await recover_voided_orders(db, voided)

    async def run(self):
        after = ""
        while True:
            if time.monotonic() >= self.voided_due:
                # 실패해도 다음 시간까지 다시 부르지 않는다(권한 오류로 매분 조회하지 않게).
                self.voided_due = time.monotonic() + VOIDED_INTERVAL_SECONDS
                try:
                    await self.recover_voided()
                except Exception as exc:
                    logger.warning("subscription.voided_scan_failed type=%s", type(exc).__name__)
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
                                await sync_subscription(db, self.client(), purchase_token=row.purchase_token)
                    except Exception as exc:
                        # 토큰/주문 응답/개인 정보가 담길 수 있는 예외 원문을 로그에 남기지 않는다.
                        logger.warning("subscription.reconcile_failed key=%s type=%s", key, type(exc).__name__)
                    await asyncio.sleep(1)
            except Exception as exc:
                logger.warning("subscription.reconcile_scan_failed type=%s", type(exc).__name__)
            await asyncio.sleep(60)
