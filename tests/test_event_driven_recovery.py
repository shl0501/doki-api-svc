from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.models import ChatStreamTurn, ChattingHistory
from app.services.character.chat_svc_events import RunEventV1
from app.services.conversation import event_driven_recovery as recovery
from tests.test_run_event_application import maker, seed_event
from tests.chat_clients import make_chat


async def test_due_recovery_applies_accepted_terminal_without_feed_or_point_get(maker, monkeypatch):
    turn_id, payload = await seed_event(maker)
    remote = AsyncMock(return_value=[(RunEventV1.parse(payload), None)])
    monkeypatch.setattr(recovery.transport, 'recover_generations', remote)
    assert await recovery.recover_due_turns(make_chat(), maker, limit=1) == 1
    assert await recovery.recover_due_turns(make_chat(), maker, limit=1) == 0
    assert remote.await_count == 1
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.status == 'completed' and turn.committed_turn_no == 1
        assert len(list(await db.scalars(select(ChattingHistory)))) == 3


@pytest.mark.parametrize('error', [None, 'GENERATION_IDENTITY_CONFLICT'])
async def test_pending_backoff_and_permanent_quarantine_do_not_spin(maker, monkeypatch, error):
    turn_id, _ = await seed_event(maker)
    remote = AsyncMock(return_value=[(None, error)])
    monkeypatch.setattr(recovery.transport, 'recover_generations', remote)
    assert await recovery.recover_due_turns(make_chat(), maker) == 1
    assert await recovery.recover_due_turns(make_chat(), maker) == 0
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.status == 'streaming'
        assert (turn.reconcile_quarantined_at is not None) == (error is not None)
        assert turn.reconcile_claim_token is None


async def test_recovery_claim_cancellation_retains_finite_lease(maker, monkeypatch):
    import asyncio
    turn_id, _ = await seed_event(maker)
    monkeypatch.setattr(recovery.transport, 'recover_generations', AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await recovery.recover_due_turns(make_chat(), maker)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.reconcile_claim_token is not None and turn.reconcile_lease_until is not None
    assert await recovery.recover_due_turns(make_chat(), maker) == 0


async def test_missing_legacy_receipt_uses_one_bounded_compatibility_lookup(maker, monkeypatch):
    chat = make_chat()
    from app.services.chat_stream import retrieval
    turn_id, _ = await seed_event(maker)
    monkeypatch.setattr(recovery.transport, 'recover_generations', AsyncMock(return_value=[(None, 'GENERATION_RECEIPT_UNAVAILABLE')]))
    fallback = AsyncMock()
    monkeypatch.setattr(retrieval, 'refresh_for_dispatch', fallback)
    await recovery.recover_due_turns(chat, maker)
    fallback.assert_awaited_once_with(chat, maker, turn_id=turn_id)


async def test_batch_limit_and_claim_restart_do_not_duplicate_live_work(maker, monkeypatch):
    from tests.test_run_event_application import signed
    first_id, payload = await seed_event(maker)
    async with maker() as db:
        first = await db.get(ChatStreamTurn, first_id)
        for number in range(3):
            db.add(ChatStreamTurn(id=f'due-{number}', member_id=first.member_id, character_id=first.character_id,
                chatting_room_id=first.chatting_room_id, client_message_id=f'due-client-{number}', user_message='',
                chat_svc_run_id=first.chat_svc_run_id, generation_job_id=f'due-job-{number}',
                generation_attempt=1, execution_mode='worker', status='streaming'))
        await db.commit()
    first = await recovery._claim(maker, 2)
    second = await recovery._claim(maker, 2)
    assert len(first) == len(second) == 2
    assert {turn.id for turn in first}.isdisjoint(turn.id for turn in second)
    assert await recovery._claim(maker, 2) == []
    async with maker() as db:
        for turn in first:
            row = await db.get(ChatStreamTurn, turn.id)
            row.reconcile_lease_until = datetime.now(UTC)-timedelta(seconds=1)
            row.reconcile_available_at = row.reconcile_lease_until
        await db.commit()
    assert {turn.id for turn in await recovery._claim(maker, 2)} == {turn.id for turn in first}


async def test_receipt_application_does_not_enqueue_normal_check(maker, monkeypatch):
    from types import SimpleNamespace
    from app.services.conversation import finalization as f
    from app.services.conversation.run_event_application import apply_run_event
    turn_id, payload = await seed_event(maker)
    monkeypatch.setattr('app.config.get_settings', lambda: SimpleNamespace(chat_event_driven_recovery_enabled=True))
    request = AsyncMock(side_effect=AssertionError('normal check enqueued'))
    monkeypatch.setattr(f, 'request_run', request)
    async with maker() as db:
        await apply_run_event(db, RunEventV1.parse(payload))
        await db.commit()
    request.assert_not_awaited()


@pytest.mark.parametrize('used,limit,expected', [(1, 1, 1), (1, None, 0), (1, 2, 0)])
async def test_state_exhaustion_wakes_lifecycle_without_per_turn_checks(maker, monkeypatch, used, limit, expected):
    from types import SimpleNamespace
    from app.services.conversation import finalization as f
    from app.services.conversation.run_event_application import apply_run_event
    from tests.test_run_state_projection import state_event
    from tests.test_run_event_application import signed
    _, base = await seed_event(maker)
    payload = state_event(base, used=used).to_wire() | {'turnLimit': limit}
    monkeypatch.setattr('app.config.get_settings', lambda: SimpleNamespace(chat_event_driven_recovery_enabled=True))
    request = AsyncMock()
    monkeypatch.setattr(f, 'request_run', request)
    async with maker() as db:
        await apply_run_event(db, RunEventV1.parse(signed(payload)))
        await db.commit()
    assert request.await_count == expected


async def test_history_read_does_not_run_reconciliation(maker, monkeypatch):
    from types import SimpleNamespace
    from app.services.conversation import service
    turn_id, _ = await seed_event(maker)
    monkeypatch.setattr(service, 'get_settings', lambda: SimpleNamespace(chat_event_driven_recovery_enabled=True, chat_history_batch_enabled=True))
    reconcile = AsyncMock(side_effect=AssertionError('history read repaired state'))
    monkeypatch.setattr(service, 'reconcile_turns', reconcile)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert await service.list_messages(make_chat(), db, member_id=turn.member_id, character_id=turn.character_id) == ([], None)
    reconcile.assert_not_awaited()


async def test_live_projection_finishes_old_normal_check_without_any_remote_read(maker, monkeypatch):
    from app.services.conversation import finalization as f, finalization_worker as worker
    from app.services.conversation.run_event_application import apply_run_event
    from app.services.conversation.finalization_types import AttemptOutcome
    from tests.test_run_state_projection import state_event
    from app.config import get_settings
    _, base = await seed_event(maker)
    async with maker() as db:
        await apply_run_event(db, state_event(base))
        await f.request_run(db, run_id=base['runId'])
        claim = await f.claim_due(db, run_id=base['runId'], now=datetime.now(UTC), lease_seconds=300)
        await db.commit()
    settings = get_settings().model_copy(update={'chat_event_driven_recovery_enabled': True})
    monkeypatch.setattr(worker, 'get_settings', lambda: settings)
    remote = AsyncMock(side_effect=AssertionError('normal projected check performed GET'))
    monkeypatch.setattr(worker, '_read_run', remote)
    assert await worker.process_claim(make_chat(), maker, claim) == AttemptOutcome.NOT_EXHAUSTED
    remote.assert_not_awaited()


async def test_rollback_flag_still_claims_only_previously_owned_recovery(maker):
    turn_id, _ = await seed_event(maker)
    assert await recovery._claim(maker, 1, owned_only=True) == []
    claimed = await recovery._claim(maker, 1)
    assert len(claimed) == 1
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.reconcile_lease_until = datetime.now(UTC)-timedelta(seconds=1)
        turn.reconcile_available_at = turn.reconcile_lease_until
        await db.commit()
    assert len(await recovery._claim(maker, 1, owned_only=True)) == 1


async def test_missing_projection_uses_scalar_control_without_sweeping_turns(maker, monkeypatch):
    from app.services.conversation import finalization as f, finalization_worker as worker, finalization_lifecycle as lifecycle
    from app.services.character import chat_svc_control
    from app.services.conversation.finalization_types import AttemptOutcome
    from app.config import get_settings
    from tests.services.test_chat_svc_control import snapshot
    _, base = await seed_event(maker)
    async with maker() as db:
        await f.request_run(db, run_id=base['runId'])
        claim = await f.claim_due(db, run_id=base['runId'], now=datetime.now(UTC), lease_seconds=300)
        await db.commit()
    settings = get_settings().model_copy(update={'chat_event_driven_recovery_enabled': True, 'chat_lifecycle_commands_enabled': True})
    monkeypatch.setattr(worker, 'get_settings', lambda: settings)
    monkeypatch.setattr(lifecycle, 'get_settings', lambda: settings)
    control = chat_svc_control.RunControl.model_validate(snapshot() | {
        'runId': base['runId'], 'ownerId': base['ownerId'], 'characterUid': base['characterUid'], 'chapterUid': base['chapterUid']})
    monkeypatch.setattr(chat_svc_control, 'read_control', AsyncMock(return_value=control))
    monkeypatch.setattr(lifecycle.transport, 'read_status', AsyncMock(side_effect=AssertionError('old status read')))
    monkeypatch.setattr(worker, '_completed_turns_available', AsyncMock(side_effect=AssertionError('normal generation sweep')))
    assert await worker.process_claim(make_chat(), maker, claim) == AttemptOutcome.NOT_EXHAUSTED


async def test_schedule_retains_one_due_intent_and_does_not_extend_live_lease(maker):
    turn_id, _ = await seed_event(maker)
    due = datetime.now(UTC)+timedelta(seconds=30)
    async with maker() as db:
        await recovery.schedule_turn_recovery(db, turn_id, due)
        await recovery.schedule_turn_recovery(db, turn_id, due+timedelta(seconds=30))
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.recovery_owner_version == 1
        assert recovery.f._utc(turn.reconcile_available_at) == due
        await db.commit()
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.reconcile_available_at = datetime.now(UTC)-timedelta(seconds=1)
        await db.commit()
    claimed = (await recovery._claim(maker, 1))[0]
    async with maker() as db:
        await recovery.schedule_turn_recovery(db, turn_id, due)
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.reconcile_claim_token == claimed.reconcile_claim_token
        assert recovery.f._utc(turn.reconcile_available_at) == recovery.f._utc(claimed.reconcile_available_at)


async def test_closed_canonical_state_and_fresh_404_retire_unaccepted_request(maker, monkeypatch):
    from app.services.character import chat_svc
    from app.models import ChatRunFinalization
    from app.services.conversation.run_event_application import apply_run_event
    from tests.test_run_state_projection import state_event
    turn_id, base = await seed_event(maker)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.generation_job_id = None
        turn.generation_attempt = 0
        turn.execution_mode = None
        turn.last_event_id = 0
        turn.status = 'pending'
        await apply_run_event(db, state_event(base, status='COMPLETED'))
        run = await db.get(ChatRunFinalization, base['runId'])
        run.state, run.last_error_code = 'pending', 'GENERATION_PENDING'
        run.available_at = datetime.now(UTC) + timedelta(seconds=30)
        await db.commit()
    remote = AsyncMock(return_value=(404, None))
    monkeypatch.setattr(chat_svc, 'generation_result', remote)
    assert await recovery.recover_due_turns(make_chat(), maker) == 1
    remote.assert_awaited_once()
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.status == 'failed' and turn.failure_code == 'RUN_CLOSED_BEFORE_ACCEPTED'
        run = await db.get(ChatRunFinalization, base['runId'])
        assert recovery.f._utc(run.available_at) <= datetime.now(UTC)
        assert not list(await db.scalars(select(ChattingHistory)))
