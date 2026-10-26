"""Short durable claims bound duplicate lookups and prevent oldest-row starvation.

Only a scheduling lease is owned here. Generation identity and terminal writes
remain fenced by the ledger; no database transaction spans a remote request.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import case, func, or_, select, update

from app.services.common import worker_timing as timing
from app.config import get_settings
from app.models.chatting.chat_stream_turn import ChatStreamTurn as Turn
from app.services.conversation import finalization as f

MAX_RECONCILE_TURNS = 32
SWEEP_SCHEDULING_MARGIN_SECONDS = 10.0


@dataclass(frozen=True, slots=True)
class SweepResult:
    unfinished: bool
    next_due: datetime | None
    checked: int = 0


def execution_seconds():
    settings = get_settings()
    # One whole sweep has this deadline, including its claim and all serial
    # persistence/defer sessions. An unfinished suffix keeps recoverable leases.
    wait = settings.chat_rest_wait_seconds if settings.chat_rest_wait_seconds is not None else 0.0
    return (
        MAX_RECONCILE_TURNS
        * (wait + settings.chat_svc_timeout_seconds)
        + settings.call_finalization_db_timeout_seconds
    )


def lease_seconds():
    settings = get_settings()
    # Deadline cancellation drains at most one current DB command, then close
    # and invalidate. Every session, including foreground reads, uses the same
    # bounded/draining wrapper. No later phase starts after the sweep deadline.
    return (
        execution_seconds()
        + settings.call_finalization_db_timeout_seconds
        + 2 * settings.db_cleanup_timeout_seconds
        + SWEEP_SCHEDULING_MARGIN_SECONDS
    )


def invalidate(turn):
    turn.reconcile_claim_token = None
    turn.reconcile_lease_until = None
    turn.reconcile_miss_count = 0
    turn.reconcile_error_code = None
    turn.reconcile_quarantined_at = None
    # Epoch means immediately due independently of application/DB clock skew.
    turn.reconcile_available_at = datetime(1970, 1, 1, tzinfo=UTC)


def invalidation_values():
    return dict(
        reconcile_claim_token=None,
        reconcile_lease_until=None,
        reconcile_miss_count=0,
        reconcile_error_code=None,
        reconcile_quarantined_at=None,
        reconcile_available_at=datetime(1970, 1, 1, tzinfo=UTC),
    )


def claim_for_dispatch(turn, now, token):
    """The dispatching request owns this turn until Chat acknowledges its attempt.

    Every sweep and recovery claim skips a live lease, so none of them can read
    "no job yet" and fence the attempt while its POST is still in flight. The
    lease is only the bound for a request that dies without releasing.
    """
    deadline = now + timedelta(seconds=lease_seconds())
    turn.reconcile_claim_token = token
    turn.reconcile_lease_until = deadline
    turn.reconcile_available_at = deadline
    turn.reconcile_miss_count = 0
    turn.reconcile_error_code = None
    turn.reconcile_quarantined_at = None


def holds_foreign_claim(turn, now, token):
    lease = turn.reconcile_lease_until
    if turn.reconcile_claim_token in (None, token) or lease is None:
        return False
    return f._utc(lease) > now


async def release_dispatch(session_factory, turn_id, token):
    """Hand an unacknowledged dispatch back to the sweep; only our own lease."""
    async with session_factory() as db:
        await f.begin_write(db)
        await db.execute(
            update(Turn)
            .where(Turn.id == turn_id, Turn.reconcile_claim_token == token)
            .values(**invalidation_values())
        )
        await db.commit()


def conditions(*, member_id=None, character_id=None, run_id=None, turn_ids=None):
    result = [
        Turn.status.in_(("pending", "streaming")),
        Turn.chat_svc_run_id.is_not(None),
    ]
    for column, value in (
        (Turn.member_id, member_id),
        (Turn.character_id, character_id),
        (Turn.chat_svc_run_id, run_id),
    ):
        if value is not None:
            result.append(column == value)
    if turn_ids is not None:
        result.append(Turn.id.in_(tuple(turn_ids)))
    return result


async def claim(session_factory, filters, *, targeted=False):
    async with session_factory() as db:
        await f.begin_write(db)
        now = await f.database_now(db)
        where = [
            *filters,
            or_(
                Turn.reconcile_claim_token.is_(None), Turn.reconcile_lease_until <= now
            ),
        ]
        if not targeted:
            where.append(Turn.reconcile_available_at <= now)
        turns = list(
            await db.scalars(
                select(Turn)
                .where(*where)
                .order_by(Turn.reconcile_available_at, Turn.id)
                .limit(MAX_RECONCILE_TURNS)
                .with_for_update(skip_locked=True)
            )
        )
        deadline = now + timedelta(seconds=lease_seconds())
        for turn in turns:
            turn.reconcile_claim_token = uuid4()
            turn.reconcile_lease_until = deadline
            turn.reconcile_available_at = deadline
        await db.commit()
        return turns


def observed_fence(observed):
    return [
        getattr(Turn, name) == getattr(observed, name)
        for name in (
            "id",
            "status",
            "chat_svc_run_id",
            "generation_job_id",
            "generation_attempt",
            "terminal_event_id",
            "reconcile_claim_token",
        )
    ]


async def defer(session_factory, observed, *, missing=False):
    async with session_factory() as db:
        await f.begin_write(db)
        now = await f.database_now(db)
        misses = (
            min(observed.reconcile_miss_count + 1, timing.RECONCILE_MISS_CAP)
            if missing
            else 0
        )
        delay = (
            timing.reconcile_backoff_seconds(misses)
            if missing
            else timing.RECONCILE_NORMAL_DELAY_SECONDS
        )
        await db.execute(
            update(Turn)
            .where(*observed_fence(observed), Turn.reconcile_lease_until > now)
            .values(
                reconcile_available_at=now + timedelta(seconds=delay),
                reconcile_claim_token=None,
                reconcile_lease_until=None,
                reconcile_miss_count=misses,
            )
        )
        await db.commit()


async def summary(session_factory, filters, *, checked=0, targeted=False):
    async with session_factory() as db:
        now = await f.database_now(db)
        # A request can bypass delay, but the next background wake still uses
        # durable backoff (including for a corrupt missing admitted generation).
        due = case(
            (Turn.reconcile_lease_until > now, Turn.reconcile_lease_until),
            else_=Turn.reconcile_available_at,
        )
        next_due = await db.scalar(select(func.min(due)).where(*filters))
        if next_due is not None and next_due.tzinfo is None:
            next_due = next_due.replace(tzinfo=UTC)
        return SweepResult(next_due is not None, next_due, checked)
