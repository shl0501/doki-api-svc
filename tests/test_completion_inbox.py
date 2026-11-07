"""Received results survive local deferral without remote release/reclaim."""
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.models import ChatRunFinalization as Run, MemberStageSettlement
from app.models.chatting.chat_run_control_projection import ChatRunControlProjection as Control
from app.services.character.chat_svc_lifecycle import Completion
from app.services.conversation import finalization as f, finalization_lifecycle as lifecycle
from tests.test_call_lifecycle_commands import prepared, completion_for, digest, NOW
from tests.test_run_event_application import signed
from tests.chat_clients import make_chat

pytestmark = pytest.mark.asyncio


def with_state(event, **changes):
    data = event.model_dump(mode='json')
    result = data['result']
    state = dict(eventId='state:terminal', eventKind='RUN_STATE', schemaVersion=1,
        ownerId=event.userId, runId=event.runId, characterUid=str(event.characterUid),
        chapterUid=str(event.chapterUid), stateVersion=2, committedAt='2035-01-01T00:00:00Z',
        admissionClosed=True, status=result['status'], turnLimit=result['turnLimit'],
        usedTurns=result['cutoffTurn'], assessedThroughTurn=result['assessedThroughTurn'],
        cutoffTurn=result['cutoffTurn'], contentRef='release-1')
    state.update(changes)
    data['runState'] = signed(state)
    return Completion.model_validate(data)


async def test_optional_terminal_state_preserves_existing_result_digest(db):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    bundled = with_state(event)
    assert bundled.runState['stateVersion'] == 2
    assert bundled.resultDigest == event.resultDigest
    assert Completion.model_validate(event.model_dump(mode='json')).runState is None


@pytest.mark.parametrize('changes', [dict(ownerId='999'), dict(runId='another'),
    dict(characterUid=str(uuid4())), dict(chapterUid=str(uuid4())),
    dict(status='ACTIVE'), dict(admissionClosed=False), dict(cutoffTurn=0),
    dict(usedTurns=0), dict(assessedThroughTurn=0), dict(turnLimit=11), dict(cutoffTurn=None)])
async def test_foreign_or_incoherent_terminal_bundle_is_rejected(db, changes):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    with pytest.raises(ValueError):
        with_state(event, **changes)


async def test_received_result_survives_session_close_and_does_not_steal_lease(db, db_session_factory):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    assert await lifecycle.receive_completion(db, event=event, now=NOW)
    await db.commit()
    async with db_session_factory() as reopened:
        pending = await lifecycle.pending_completions(reopened, now=NOW)
        assert pending == (event,)
        claim, _ = await lifecycle.claim_completion(reopened, event=event, now=NOW, lease_seconds=120)
        await reopened.commit()
        newer = event.model_copy(update={'claimToken': uuid4()})
        assert await lifecycle.receive_completion(reopened, event=newer, now=NOW + timedelta(seconds=1))
        await reopened.commit()
        row = await reopened.get(Run, identity.run_id)
        assert row.lease_token == claim.lease_token
        assert await lifecycle.pending_completions(reopened, now=NOW + timedelta(seconds=1)) == ()
        assert (await lifecycle.pending_completions(reopened, now=NOW + timedelta(seconds=121)))[0].claimToken == newer.claimToken


async def test_conflicting_result_cannot_replace_received_proof(db):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    assert await lifecycle.receive_completion(db, event=event, now=NOW)
    data = event.model_dump(mode='json')
    data['result']['axes']['familiarity'] = 99
    data['resultDigest'] = digest(data['result'])
    assert not await lifecycle.receive_completion(db, event=Completion.model_validate(data), now=NOW)
    row = await db.get(Run, identity.run_id)
    assert row.lifecycle_completion_payload['resultDigest'] == event.resultDigest


async def test_bundled_state_is_applied_but_cursor_gap_still_defers_locally(db, db_session_factory, monkeypatch):
    from app.services.conversation import finalization_worker as worker
    from app.config import get_settings
    identity, _, _, body = await prepared(db)
    event = with_state(await completion_for(db, identity, body))
    monkeypatch.setattr(worker, 'now', lambda: NOW)
    monkeypatch.setattr(get_settings(), 'chat_event_driven_recovery_enabled', True)
    async def unfenced_sweep(*args, **kwargs):
        pytest.fail('canonical completion must check readiness under its apply transaction lock')
    monkeypatch.setattr(worker, '_completed_turns_available', unfenced_sweep)
    async def unexpected_release(*args, **kwargs):
        pytest.fail('durably received completion must not be remotely released')
    monkeypatch.setattr(lifecycle.transport, 'release_references', unexpected_release)
    assert await lifecycle.receive_completion(db, event=event, now=NOW)
    await db.commit()
    assert not await lifecycle._process_completion(make_chat(), db_session_factory, event)
    db.expire_all()
    row = await db.get(Run, identity.run_id)
    control = await db.get(Control, identity.run_id)
    assert control.status == 'COMPLETED' and control.applied_through_turn == 0
    assert row.lifecycle_completion_payload['resultDigest'] == event.resultDigest
    assert row.state == 'pending' and row.last_error_code == 'GENERATION_PENDING'
    assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == 0
    assert await lifecycle.pending_completions(db, now=NOW) == ()
    assert await lifecycle.pending_completions(db, now=NOW + timedelta(seconds=6)) == (event,)


async def test_received_legacy_result_applies_once_and_compacts_inbox(db, db_session_factory, monkeypatch):
    from app.services.conversation import finalization_worker as worker
    identity, call, _, body = await prepared(db)
    call_id = call.id
    event = await completion_for(db, identity, body)
    monkeypatch.setattr(worker, 'now', lambda: NOW)
    assert await lifecycle.receive_completion(db, event=event, now=NOW)
    await db.commit()
    assert await lifecycle._process_completion(make_chat(), db_session_factory, event)
    db.expire_all()
    row = await db.get(Run, identity.run_id)
    assert row.lifecycle_completion_payload is None

    assert await db.scalar(select(Run.run_id).where(Run.run_id == identity.run_id,
        Run.lifecycle_completion_payload.is_(None))) == identity.run_id
    assert (await f.read_call_state(db, call_id=call_id)).completed
    assert await lifecycle.receive_completion(db, event=event, now=NOW)
    await db.commit()
    assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == 1
    assert row.lifecycle_ack_pending_token == event.claimToken

async def test_legacy_proposal_state_can_include_turn_after_settlement_cutoff(db):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    bundled = with_state(event, usedTurns=2)
    assert bundled.runState['usedTurns'] > bundled.result.cutoffTurn


async def test_closed_state_can_have_null_cutoff_and_later_assessment(db):
    identity, _, _, body = await prepared(db)
    data = (await completion_for(db, identity, body)).model_dump(mode='json')
    data['commandKind'] = 'CLOSE_WITHOUT_SETTLEMENT'
    data['result'].update(kind='CLOSED', status='ABANDONED', settlement=None, axes=None,
        assessedThroughTurn=0)
    data['resultDigest'] = digest(data['result'])
    event = Completion.model_validate(data)
    bundled = with_state(event, cutoffTurn=None, assessedThroughTurn=1)
    assert bundled.runState['assessedThroughTurn'] > bundled.result.assessedThroughTurn



@pytest.mark.parametrize('canonical', [False, True])
async def test_terminal_bundle_finishes_without_separate_state_delivery(db, db_session_factory, monkeypatch, canonical):
    from app.services.conversation import finalization_worker as worker
    from app.config import get_settings
    from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt as Receipt
    identity, _, _, body = await prepared(db)
    original = await completion_for(db, identity, body)
    data = original.model_dump(mode='json')
    data['result'].update(cutoffTurn=0, assessedThroughTurn=0)
    data['resultDigest'] = digest(data['result'])
    event = with_state(Completion.model_validate(data))
    monkeypatch.setattr(worker, 'now', lambda: NOW)
    monkeypatch.setattr(get_settings(), 'chat_event_driven_recovery_enabled', canonical)
    assert await lifecycle._process_completion(make_chat(), db_session_factory, event)
    db.expire_all()
    row = await db.get(Run, identity.run_id)
    receipt = await db.get(Receipt, event.runState['eventId'])
    assert row.state == 'succeeded' and row.lifecycle_completion_payload is None
    assert receipt.state == 'applied' and receipt.claim_token is None
    assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == 1


async def test_conflicting_terminal_receipt_cannot_settle(db, db_session_factory, monkeypatch):
    from app.services.conversation import finalization_worker as worker
    identity, _, _, body = await prepared(db)
    data = (await completion_for(db, identity, body)).model_dump(mode='json')
    data['result'].update(cutoffTurn=0, assessedThroughTurn=0)
    data['resultDigest'] = digest(data['result'])
    event = with_state(Completion.model_validate(data))
    db.add(Control(run_id=identity.run_id, state_version=2, state_digest='0'*64,
        status='COMPLETED', admission_closed=True, turn_limit=10, used_turns=0,
        assessed_through_turn=0, cutoff_turn=0, applied_through_turn=0, content_ref='release-1'))
    await db.commit()
    monkeypatch.setattr(worker, 'now', lambda: NOW)
    assert not await lifecycle._process_completion(make_chat(), db_session_factory, event)
    db.expire_all()
    row = await db.get(Run, identity.run_id)
    assert row.lifecycle_applied_at is None and row.lifecycle_completion_payload is not None
    assert row.last_error_code == 'LIFECYCLE_APPLY_FAILED'
    assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == 0


async def test_redelivery_during_apply_acks_latest_received_token(db):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    assert await lifecycle.receive_completion(db, event=event, now=NOW)
    claim, _ = await lifecycle.claim_completion(db, event=event, now=NOW, lease_seconds=120)
    newer = event.model_copy(update={'claimToken': uuid4()})
    assert await lifecycle.receive_completion(db, event=newer, now=NOW)
    assert await lifecycle.apply_completion(db, claim=claim, event=event, now=NOW) == 'succeeded'
    row = await db.get(Run, identity.run_id)
    assert row.lifecycle_ack_pending_token == newer.claimToken
    assert row.lifecycle_completion_payload is None
