import pytest
from sqlalchemy import select

from app.models import ChatStreamTurn
from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt
from app.services.character.chat_svc_events import RunEventV1
from app.services.conversation.run_event_application import ApplyOutcome, apply_run_event
from tests.test_run_event_application import maker, seed_event, signed


def state_event(base, *, version=2, status='ACTIVE', used=0):
    common = {key: base[key] for key in ('ownerId','runId','characterUid','chapterUid','committedAt')}
    return RunEventV1.parse(signed(dict(common, eventId=f'state:{version}', eventKind='RUN_STATE',
        schemaVersion=1, stateVersion=version, admissionClosed=status != 'ACTIVE', status=status,
        turnLimit=None, usedTurns=used, assessedThroughTurn=used, cutoffTurn=None, contentRef='release-1')))


async def test_newer_scalar_state_applies_and_lower_version_never_regresses(maker):
    from app.models.chatting.chat_run_control_projection import ChatRunControlProjection
    _, base = await seed_event(maker)
    async with maker() as db:
        assert await apply_run_event(db, state_event(base, version=10, used=2)) == ApplyOutcome.APPLIED
        assert await apply_run_event(db, state_event(base, version=8, used=1)) == ApplyOutcome.APPLIED
        await db.commit()
        control = await db.get(ChatRunControlProjection, base['runId'])
        assert (control.state_version, control.used_turns, control.turn_limit) == (10, 2, None)
        assert control.applied_through_turn == 0


async def test_terminal_state_ack_waits_for_contiguous_committed_dialogue(maker):
    from app.models.chatting.chat_run_control_projection import ChatRunControlProjection
    from app.services.conversation import finalization as f
    turn1, base = await seed_event(maker)
    async with maker() as db:
        first = await db.get(ChatStreamTurn, turn1)
        db.add(ChatStreamTurn(member_id=first.member_id, character_id=first.character_id,
            chatting_room_id=first.chatting_room_id, client_message_id='client-2', user_message='',
            chat_svc_run_id=first.chat_svc_run_id, generation_job_id='job-2', generation_attempt=1,
            execution_mode='worker', status='streaming'))
        await db.commit()
    second = dict(base, eventId='generation:8', jobId='job-2', terminalEventId='8', turnNo=2)
    second['canonicalResultRef'] = dict(base['canonicalResultRef'], jobId='job-2', terminalEventId='8')
    terminal = state_event(base, status='ABANDONED', used=2)  # FREE close has null cutoff.
    async with maker() as db:
        assert await apply_run_event(db, terminal) == ApplyOutcome.DEFERRED
        assert await apply_run_event(db, RunEventV1.parse(signed(second))) == ApplyOutcome.APPLIED
        assert await apply_run_event(db, terminal) == ApplyOutcome.DEFERRED
        await db.commit()
        control = await db.get(ChatRunControlProjection, base['runId'])
        assert control.applied_through_turn == 0
        assert await f._unfinished_reference_due(db, base['runId']) is not None
        assert not (await db.get(ChatRunEventReceipt, 'state:2')).ack_pending
    async with maker() as db:
        assert await apply_run_event(db, RunEventV1.parse(base)) == ApplyOutcome.APPLIED
        assert await apply_run_event(db, terminal) == ApplyOutcome.APPLIED
        await db.commit()
        assert (await db.get(ChatRunControlProjection, base['runId'])).applied_through_turn == 2
        assert await f._unfinished_reference_due(db, base['runId']) is None
        assert (await db.get(ChatRunEventReceipt, 'state:2')).ack_pending


async def test_failure_without_commit_does_not_advance_dialogue_cursor(maker):
    from app.models.chatting.chat_run_control_projection import ChatRunControlProjection
    _, base = await seed_event(maker)
    failed = dict(base, outcome='FAILED', errorCode='PROVIDER_FAILURE', retryable=True,
        committedTurnNo=None, canonicalResultRef=None, segmentCount=0)
    async with maker() as db:
        assert await apply_run_event(db, RunEventV1.parse(signed(failed))) == ApplyOutcome.APPLIED
        assert await apply_run_event(db, state_event(base, status='ABANDONED', used=0)) == ApplyOutcome.APPLIED
        await db.commit()
        assert (await db.get(ChatRunControlProjection, base['runId'])).applied_through_turn == 0

async def test_completion_cutoff_stricter_than_cached_state_stays_pending(maker):
    from app.services.conversation import finalization as f
    turn_id, base = await seed_event(maker)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.status = 'failed'
        turn.failure_code = 'PROVIDER_FAILURE'
        turn.failure_retryable = False
        assert await apply_run_event(db, state_event(base, status='ABANDONED', used=0)) == ApplyOutcome.APPLIED
        assert await f._unfinished_reference_due(db, base['runId'], required_turn_no=1) is not None


async def test_same_state_version_conflict_and_rollback_have_no_partial_projection(maker):
    from app.models.chatting.chat_run_control_projection import ChatRunControlProjection
    _, base = await seed_event(maker)
    async with maker() as db:
        assert await apply_run_event(db, state_event(base, version=10, used=2)) == ApplyOutcome.APPLIED
        await db.rollback()
    async with maker() as db:
        assert await db.get(ChatRunControlProjection, base['runId']) is None
        assert await apply_run_event(db, state_event(base, version=10, used=2)) == ApplyOutcome.APPLIED
        await db.commit()
        assert await apply_run_event(db, state_event(base, version=10, used=3)) == ApplyOutcome.QUARANTINED
        assert (await db.get(ChatRunControlProjection, base['runId'])).used_turns == 2

async def test_legacy_completed_turn_without_history_cannot_gain_committed_cursor_marker(maker):
    from datetime import UTC, datetime
    from app.services.chat_stream.persistence import persist_terminal_attempt, InvalidTerminalEvent
    from app.services.chat_stream.types import GenerationExecutionMode, NormalizedStreamFrame
    turn_id, base = await seed_event(maker)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.status = 'completed'
        turn.terminal_event_id = 7
        await db.commit()
    frame = NormalizedStreamFrame(raw=b'', event='output_ready', event_id=7,
        generation_job_id='job-1', attempt=1, terminal=True,
        data={'turnNo':1, 'segments':[{'text':'one'}]})
    with pytest.raises(InvalidTerminalEvent, match='history'):
        await persist_terminal_attempt(maker, turn_id, frame, occurred_at=datetime(2026,9,9,tzinfo=UTC),
            run_id=base['runId'], execution_mode=GenerationExecutionMode.WORKER)
    async with maker() as db:
        assert (await db.get(ChatStreamTurn, turn_id)).committed_turn_no is None


@pytest.mark.parametrize('terminal_first', [False, True])
async def test_free_end_newly_ready_receipt_advances_durable_due(maker, terminal_first, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "chat_run_events_enabled", True)
    from datetime import timedelta
    from app.models import ChatRunFinalization
    from app.services.conversation import finalization as f
    _, base = await seed_event(maker)
    terminal = state_event(base, status='ABANDONED', used=1)
    generation = RunEventV1.parse(base)
    async with maker() as db:
        run = await db.get(ChatRunFinalization, base['runId'])
        run.close_without_settlement = True
        run.state, run.last_error_code = 'pending', 'GENERATION_PENDING'
        future = await f.database_now(db) + timedelta(seconds=5)
        run.available_at = future
        version = run.request_version
        first, last = (terminal, generation) if terminal_first else (generation, terminal)
        await apply_run_event(db, first)
        assert f._utc(run.available_at) == future
        await apply_run_event(db, last)
        assert f._utc(run.available_at) < future
        assert run.request_version == version and run.lease_token is None
        due = run.available_at
        assert await apply_run_event(db, last) == ApplyOutcome.DUPLICATE
        assert run.available_at == due
        await db.commit()


async def test_ready_receipt_does_not_replace_running_completion_lease(maker):
    from datetime import timedelta
    from app.models import ChatRunFinalization
    from app.services.conversation import finalization as f
    _, base = await seed_event(maker)
    async with maker() as db:
        run = await db.get(ChatRunFinalization, base['runId'])
        run.close_without_settlement = True
        run.state, run.last_error_code = 'running', 'GENERATION_PENDING'
        from uuid import uuid4
        token = run.lease_token = uuid4()
        run.claimed_version = run.request_version
        future = await f.database_now(db) + timedelta(seconds=5)
        run.available_at = future
        run.lease_until = future
        await apply_run_event(db, RunEventV1.parse(base))
        await apply_run_event(db, state_event(base, status='ABANDONED', used=1))
        assert run.state == 'running' and run.lease_token == token
        assert f._utc(run.available_at) == future
        assert f._utc(run.lease_until) == future


async def test_confirmed_closure_keeps_the_cursor_gate_and_never_regresses(maker):
    """확인된 종료는 상태만 옮긴다. 반영 안 된 턴이 있으면 관문은 여전히 닫혀 있고, 이미 종료된
    투영은 되돌리지 않으며, 종료가 아닌 상태는 받지 않는다."""
    from app.models.chatting.chat_run_control_projection import ChatRunControlProjection
    from app.services.conversation import finalization as f
    from app.services.conversation.run_state_projection import ConfirmedClosure, confirm_closure
    _, base = await seed_event(maker)
    async with maker() as db:
        assert await apply_run_event(db, state_event(base, status='ACTIVE', used=0)) == ApplyOutcome.APPLIED
        await db.commit()
        assert await f._unfinished_reference_due(db, base['runId']) is not None
        # 사용 턴 2, 반영 0 — 종료가 확인돼도 cursor 가 막는다.
        await confirm_closure(db, base['runId'], ConfirmedClosure('ABANDONED', 2))
        control = await db.get(ChatRunControlProjection, base['runId'])
        assert (control.status, control.admission_closed, control.used_turns) == ('ABANDONED', True, 2)
        assert await f._unfinished_reference_due(db, base['runId']) is not None
        await confirm_closure(db, base['runId'], ConfirmedClosure('COMPLETED', 1))
        assert (control.status, control.used_turns) == ('ABANDONED', 2), 'never regresses'
        with pytest.raises(ValueError):
            await confirm_closure(db, base['runId'], ConfirmedClosure('ACTIVE'))


async def test_confirmed_closure_leaves_runs_without_projection_alone(maker):
    from app.models.chatting.chat_run_control_projection import ChatRunControlProjection
    from app.services.conversation.run_state_projection import ConfirmedClosure, confirm_closure
    _, base = await seed_event(maker)
    async with maker() as db:
        assert await confirm_closure(db, base['runId'], ConfirmedClosure('ABANDONED', 1)) is None
        assert await db.get(ChatRunControlProjection, base['runId']) is None
