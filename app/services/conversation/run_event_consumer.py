"""Fixed sequential receipt consumer with durable, token-fenced ACK retries."""
import asyncio
import logging
from datetime import timedelta

from sqlalchemy import or_, select, update

from app.config import get_settings
from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt as Receipt
from app.models.chatting.chat_run_control_projection import ChatRunControlProjection as Control
from app.models import ChatStreamTurn
from app.services.character import chat_svc_events as transport
from app.services.conversation import finalization as f
from app.services.conversation.run_event_application import apply_run_event, ApplyOutcome

from app.services.conversation import receipt_diagnostics as diagnostics

logger = logging.getLogger(__name__)


async def consume_once(session_factory, limit=20):
    from app.services.conversation.finalization_worker import _session, _worker_for
    claims = await diagnostics.observe('claim', transport.claim_events(limit=limit), result_count=True)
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
                    manifests = await diagnostics.observe('resolve', transport.resolve_events([claim.event]))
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
                await diagnostics.observe('release', transport.release_event(claim.acknowledgement(), retry_after_seconds=5))
            else:
                logger.warning('run event quarantined')
    finally:
        claims.clear()
        claim = None
    return applied


async def flush_event_acks(session_factory, limit=20):
    from app.services.conversation.finalization_worker import _session
    if type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError('ack batch must be 1..20')
    async with _session(session_factory) as db:
        now = await f.database_now(db)
        rows = (await db.execute(select(
            Receipt.event_id, Receipt.claim_token, Receipt.schema_version, Receipt.digest,
        ).where(Receipt.state == 'applied', Receipt.ack_pending.is_(True),
                Receipt.claim_token.is_not(None), Receipt.next_due <= now)
          .order_by(Receipt.next_due, Receipt.event_id).limit(limit))).all()
    acknowledged = 0
    for event_id, token, version, digest in rows:
        reference = dict(eventId=event_id, claimToken=token, schemaVersion=version, digest=digest)
        try:
            success = await diagnostics.observe('ack', transport.ack_event(reference))
        except transport.RunEventTransportError:
            success = False
        async with _session(session_factory) as db:
            now = await f.database_now(db)
            values = {'next_due': now + timedelta(seconds=5)}
            if success:
                values.update(ack_pending=False, payload=None)
            result = await db.execute(update(Receipt).where(
                Receipt.event_id == event_id, Receipt.claim_token == token,
                Receipt.digest == digest, Receipt.ack_pending.is_(True),
            ).values(**values))
            await db.commit()
            if success and result.rowcount:
                acknowledged += 1
    return acknowledged


async def consume_events(session_factory, *, poll_seconds):
    from app.services.conversation import finalization_worker as worker
    while True:
        had_work = False
        try:
            with diagnostics.loop_trace():
                async with diagnostics.permit(worker._execution_budget().receipt_permit()):
                    async with asyncio.timeout(60):
                        # ACK work remains enabled after rollout is switched off.
                        with diagnostics.phase('ack_batch') as batch:
                            batch.count = await flush_event_acks(session_factory)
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
                            had_work = bool(await consume_once(session_factory, limit=20))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning('run event consumer failed error_type=%s', type(exc).__name__)
        if not had_work:
            await asyncio.sleep(poll_seconds)
