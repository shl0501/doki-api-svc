"""Fixed receipt and ACK loops with durable, token-fenced retries."""
from app.services.character.chat_svc_http import ChatSvcClients
import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.services.common import worker_timing as timing
from app.config import get_settings
from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt as Receipt
from app.models.chatting.chat_run_control_projection import ChatRunControlProjection as Control
from app.models import ChatStreamTurn
from app.services.character import chat_svc_events as transport
from app.services.conversation import finalization as f
from app.services.conversation.run_event_application import (
    ApplyOutcome,
    apply_run_event,
    receipt_retry_after,
)

from app.services.conversation import receipt_diagnostics as diagnostics
from app.services.common.db_work_budget import adopt_role

logger = logging.getLogger(__name__)


async def consume_once(chat: ChatSvcClients, session_factory, limit=timing.LOOP_BATCH_LIMIT):
    from app.services.conversation.finalization_worker import _session, _worker_for
    claims = await diagnostics.observe('claim', transport.claim_events(chat, limit=limit), result_count=True)
    applied = 0
    claim = None
    try:
        for claim in claims:
            with diagnostics.phase('apply') as measurement:
                measurement.count = 1
                async with _session(session_factory) as db:
                    await f.begin_write(db)
                    outcome = await apply_run_event(db, claim.event)
                    row = await db.get(Receipt, claim.event.to_wire()['eventId'])
                    if row is not None and row.digest == claim.event.to_wire()['digest']:
                        # A delayed old claim must not replace a more recent lease.
                        if row.claim_until is None or claim.claim_deadline > f._utc(row.claim_until):
                            row.claim_token = claim.claim_token
                            row.claim_until = claim.claim_deadline
                            if outcome in (ApplyOutcome.APPLIED, ApplyOutcome.DUPLICATE):
                                row.ack_pending = True
                                row.next_due = await f.database_now(db)
                    await db.commit()
            if outcome == ApplyOutcome.DEFERRED and row is not None and row.error_code in {
                'TURN_NOT_BOUND', 'ATTEMPT_NOT_BOUND',
            }:
                from app.services.conversation.run_event_recovery import recover_event
                try:
                    manifests = await diagnostics.observe('resolve', transport.resolve_events(chat, [claim.event]))
                    if await diagnostics.observe('apply', recover_event(session_factory, claim.event, manifests[0])):
                        outcome = ApplyOutcome.APPLIED
                except transport.RunEventTransportError:
                    pass  # Retain the durable deferred fact and release its lease.
            if outcome == ApplyOutcome.APPLIED:
                # Both direct apply and recovered apply have committed here.
                # Wake only fixed local consumers; durable due times and all
                # claim/cutoff fences remain authoritative across processes.
                runner = _worker_for(session_factory)
                if runner is not None:
                    runner.wake_completions()
            if outcome in (ApplyOutcome.APPLIED, ApplyOutcome.DUPLICATE):
                applied += 1
            elif outcome == ApplyOutcome.DEFERRED:
                # next_due and the absence of a product effect are committed
                # before releasing the exact remote lease.
                # 간격 계산에는 DB 시각이 필요 없다 — release 마다 세션을 더 열지 않는다.
                retry = receipt_retry_after(claim.event.to_wire(), datetime.now(UTC))
                await diagnostics.observe('release', transport.release_event(chat, claim.acknowledgement(), retry_after_seconds=retry))
            else:
                logger.warning('run event quarantined')
    finally:
        claims.clear()
        claim = None
    return applied


async def flush_event_acks(chat: ChatSvcClients, session_factory, limit=timing.LOOP_BATCH_LIMIT):
    from app.services.conversation.finalization_worker import _session
    if type(limit) is not int or not 1 <= limit <= timing.LOOP_BATCH_LIMIT:
        raise ValueError('ack batch must be 1..20')
    async with _session(session_factory) as db:
        now = await f.database_now(db)
        rows = (await db.execute(select(
            Receipt.event_id, Receipt.claim_token, Receipt.schema_version, Receipt.digest,
        ).where(Receipt.state == 'applied', Receipt.ack_pending.is_(True),
                Receipt.claim_token.is_not(None), Receipt.next_due <= now)
          .order_by(Receipt.next_due, Receipt.event_id).limit(limit))).all()
    if not rows:
        return 0
    references = [
        dict(eventId=event_id, claimToken=token, schemaVersion=version, digest=digest)
        for event_id, token, version, digest in rows
    ]
    # The read session is closed before HTTP. Missing proof retains the exact
    # durable reference for retry; an old response cannot clear a newer lease.
    try:
        proven = set(await diagnostics.observe('ack', transport.ack_events(chat, references)))
    except transport.RunEventTransportError:
        proven = set()
    acknowledged = 0
    async with _session(session_factory) as db:
        now = await f.database_now(db)
        for event_id, token, version, digest in rows:
            values = {'next_due': now + timedelta(seconds=timing.RECEIPT_RETRY_SECONDS)}
            if event_id in proven:
                values.update(ack_pending=False, payload=None)
            result = await db.execute(update(Receipt).where(
                Receipt.event_id == event_id, Receipt.claim_token == token,
                Receipt.schema_version == version, Receipt.digest == digest,
                Receipt.state == 'applied', Receipt.ack_pending.is_(True),
            ).values(**values))
            if event_id in proven and result.rowcount:
                acknowledged += 1
        await db.commit()
    return acknowledged


async def consume_events(chat: ChatSvcClients, session_factory, *, poll_seconds):
    adopt_role("background")
    from app.services.conversation import finalization_worker as worker
    while True:
        had_work = False
        try:
            with diagnostics.loop_trace():
                # This is one fixed task. It cannot run twice at once, so an
                # execution permit here bounded nothing that the task count did
                # not already bound. Its database stages still take the
                # background DB permit through worker._session.
                async with asyncio.timeout(timing.LOOP_PASS_TIMEOUT_SECONDS):
                    with diagnostics.phase('enrollment'):
                        async with worker._session(session_factory) as db:
                            # Protocol enrollment survives flag rollback: an unseen
                            # successor may arrive after every existing fact was ACKed.
                            pending = await db.scalar(select(Control.run_id).limit(1))
                            if pending is None:
                                pending = await db.scalar(select(Receipt.event_id).limit(1))
                            if pending is None:
                                pending = await db.scalar(select(ChatStreamTurn.id).where(
                                    ChatStreamTurn.recovery_owner_version == 1,
                                    ChatStreamTurn.reconcile_quarantined_at.is_(None),
                                    ChatStreamTurn.status.in_(['pending', 'streaming']),
                                ).limit(1))
                    if get_settings().chat_run_events_enabled or pending is not None:
                        had_work = bool(await consume_once(chat, session_factory, limit=timing.LOOP_BATCH_LIMIT))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning('run event consumer failed error_type=%s', type(exc).__name__)
        if not had_work:
            await asyncio.sleep(poll_seconds)


async def consume_event_acks(chat: ChatSvcClients, session_factory, *, poll_seconds):
    """Drain ACKs in one fixed task; the task itself is the bound."""
    adopt_role("background")
    while True:
        acknowledged = 0
        try:
            with diagnostics.loop_trace():
                async with asyncio.timeout(timing.LOOP_PASS_TIMEOUT_SECONDS):
                    # Already accepted receipts drain after rollout is disabled.
                    with diagnostics.phase('ack_batch') as batch:
                        batch.count = acknowledged = await flush_event_acks(chat, session_factory)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning('run event ack worker failed error_type=%s', type(exc).__name__)
        await asyncio.sleep(0 if acknowledged else poll_seconds)
