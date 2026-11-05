"""탈퇴 범위와 거래 기록 파기.

탈퇴(`services.member.delete`)는 회원 행만 지운다. 회원을 가리키는 표는 함께 지워지고, 거래
당사자를 가리키는 표는 남는다. 남은 기록은 처리방침(`app/legal/documents_v2.py`)이 정한 기간이
지나면 여기서 기록마다 파기한다.

    대금결제·공급 기록   5년   결제, 원장, 구매, 쇼츠 권한, 특별행동 권한, 사진 해금
    신고 기록           처리 완료 후 3년. 처리되지 않은 신고는 기한이 시작되지 않았으므로 두지 않는다.

파기 대상은 회원이 없는 당사자(탈퇴했거나 처음부터 누구인지 모르는 거래)의 기록뿐이다. 회원이
있는 동안의 기록은 서비스가 쓰고 있으므로 건드리지 않는다. 남길 기록이 하나도 없는 당사자는
연락처·지갑과 함께 지운다.

아래 두 목록은 계약 시험(`tests/test_withdrawal_scope_contract.py`)이 모델 FK 와 대조한다. 회원이나
당사자를 가리키는 표를 새로 만들면 어느 쪽인지 여기에 적어야 시험이 통과한다.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timezone

from sqlalchemy import ColumnElement, Table, delete, exists, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base
from app.models.member.member import Member

logger = logging.getLogger(__name__)

#: 회원을 가리켜 탈퇴와 함께 지워지는 표(`ondelete="CASCADE"`).
DELETED_WITH_MEMBER = frozenset(
    {
        "action_consent",
        "auth_session",
        "billing_key",
        "character_block",
        "character_follow",
        "character_swipe",
        "chat_run_finalization",
        "chat_stream_turn",
        "chatting_room",
        "gallery_like",
        "member_attendance",
        "member_call_allowance",
        "call_allowance_debit",
        "message_allowance_debit",
        "member_auth",
        "member_character",
        "member_consent",
        "member_consent_history",
        "member_device",
        "member_feedback",
        "member_feedback_prompt",
        "member_identity",
        "member_notification_permission",
        "member_social_auth",
        "member_stage_settlement",
        "morning_call_schedule",
        "offerwall_reward",
        "shorts_like",
        "shorts_view",
        "video_chatting",
    }
)

#: 회원 끈만 비우는 표(`ondelete="SET NULL"`). 사전등록 보상 기록이다.
UNLINKED_FROM_MEMBER = frozenset({"app_preregistration"})

#: 당사자를 가리키는 표의 보존 기한: (기한이 시작되는 시각 칸 — 앞의 것이 비면 다음 것, 년).
#: 파기는 이 순서로 한다 — 원장을 가리키는 구매·권한을 원장보다 먼저 지운다. 지갑은 기한이
#: 없고 당사자와 함께 지운다.
PURGE_RULES: dict[str, tuple[tuple[str, ...], int] | None] = {
    "google_subscription": (("expires_at",), 5),
    "subscription_terms_acceptance": (("accepted_at",), 5),
    "subscription_account": (("created_at",), 5),
    "content_report": (("resolved_at",), 3),
    "member_photo_unlock": (("unlocked_at",), 5),
    "member_special_clip_entitlement": (("granted_at",), 5),
    "member_shorts_entitlement": (("granted_at",), 5),
    "member_product_purchase": (("refunded_at", "purchased_at"), 5),
    "payment": (("updated_at", "created_at"), 5),
    "credit_history": (("created_at",), 5),
    "user_credit": None,
}

#: 여러 프로세스가 같은 날 파기를 돌려도 한 번만 돈다(PostgreSQL 권고 잠금 키).
PURGE_LOCK_KEY = 0x50415254


def _table(name: str) -> Table:
    return Base.metadata.tables[name]


def _without_member(column) -> ColumnElement[bool]:
    return ~exists().where(Member.id == column)


def _years_before(now: datetime, years: int) -> datetime:
    try:
        return now.replace(year=now.year - years)
    except ValueError:  # 2월 29일
        return now.replace(year=now.year - years, day=28)


def _started(table: Table, columns: tuple[str, ...]):
    if len(columns) == 1:
        return table.c[columns[0]]
    return func.coalesce(*(table.c[name] for name in columns))


async def purge_expired(db: AsyncSession, *, now: datetime) -> dict[str, int]:
    """기한이 지난 기록을 파기하고 표마다 지운 행 수를 낸다. 커밋까지 한다."""
    if db.bind.dialect.name == "postgresql":
        locked = await db.scalar(
            text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": PURGE_LOCK_KEY}
        )
        if not locked:
            await db.rollback()
            return {}

    purged: dict[str, int] = {}
    history = _table("credit_history")
    for name, rule in PURGE_RULES.items():
        if rule is None:
            continue
        columns, years = rule
        table = _table(name)
        condition = [
            _without_member(table.c.party_id),
            _started(table, columns) < _years_before(now, years),
        ]
        if table is history:
            # 남아 있는 구매·특별행동 권한이 가리키는 원장은 그 기록과 함께 간다.
            for referrer in ("member_product_purchase", "member_special_clip_entitlement"):
                ref = _table(referrer)
                condition.append(~exists().where(ref.c.credit_history_id == history.c.id))
        result = await db.execute(delete(table).where(*condition))
        purged[name] = result.rowcount

    # 환불 선도착 방지 해시는 연결된 구독 보존이 끝난 뒤 5년 기준으로 파기한다.
    tombstones, subscriptions = _table("subscription_voided_order"), _table("google_subscription")
    result = await db.execute(delete(tombstones).where(
        tombstones.c.created_at < _years_before(now, 5),
        ~exists().where(subscriptions.c.token_key == tombstones.c.token_key),
    ))
    purged["subscription_voided_order"] = result.rowcount

    # 원장이 모두 파기된 lot 은 더 가리킬 기록이 없다.
    lot, movement, wallet = _table("credit_lot"), _table("credit_lot_movement"), _table("user_credit")
    result = await db.execute(
        delete(lot).where(
            lot.c.user_credit_id.in_(
                select(wallet.c.id).where(_without_member(wallet.c.party_id))
            ),
            ~exists().where(movement.c.credit_lot_id == lot.c.id),
        )
    )
    purged["credit_lot"] = result.rowcount

    party = _table("party")
    leftovers = [
        ~exists().where(_table(name).c.party_id == party.c.id)
        for name, rule in PURGE_RULES.items()
        if rule is not None
    ]
    lots_left = ~exists().where(
        lot.c.user_credit_id == wallet.c.id, wallet.c.party_id == party.c.id
    )
    result = await db.execute(
        delete(party).where(_without_member(party.c.id), *leftovers, lots_left)
    )
    purged["party"] = result.rowcount
    await db.commit()
    if any(purged.values()):
        logger.info("retention.purged %s", purged)
    return purged


class RetentionPurgeWorker:
    """하루에 한 번 `purge_expired` 를 돈다. 제어 역할 프로세스에서만 띄운다."""

    def __init__(self, session_factory, *, interval_seconds: float = 24 * 60 * 60) -> None:
        self._session_factory = session_factory
        self._interval_seconds = interval_seconds
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="retention-purge")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _run(self) -> None:
        while True:
            try:
                async with self._session_factory() as db:
                    await purge_expired(db, now=datetime.now(timezone.utc))
            except Exception:
                logger.exception("retention.purge_failed")
            await asyncio.sleep(self._interval_seconds)
