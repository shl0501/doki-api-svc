from datetime import timedelta

import pytest

from sqlalchemy import func, select

from app.models import ChatRunFinalization, ChatStreamTurn, ChattingHistory, ChattingRoom, MemberStageSettlement
from app.services.character.chat_svc_events import RunEventV1
from app.services.conversation import finalization as f, finalization_lifecycle as lifecycle
from app.services.conversation.run_event_application import ApplyOutcome, apply_run_event
from tests.test_call_lifecycle_commands import NOW, prepared, completion_for
from tests.test_run_event_application import signed
from tests.test_run_state_projection import state_event


@pytest.mark.parametrize("event_driven", [False, True])
async def test_completion_before_generation_preserves_effect_and_ack_boundary(db, monkeypatch, event_driven):
    from app.config import get_settings
    settings = get_settings().model_copy(update={"chat_event_driven_recovery_enabled": event_driven})
    monkeypatch.setattr("app.config.get_settings", lambda: settings)
    identity, call, _, body = await prepared(db)
    completion = await completion_for(db, identity, body)
    room = await db.scalar(select(ChattingRoom))
    turn = ChatStreamTurn(member_id=identity.member_id, character_id=identity.character_id,
        chatting_room_id=room.id, video_chatting_id=call.id, client_message_id='pending-commit',
        user_message='', chat_svc_run_id=identity.run_id, generation_job_id='job-1',
        generation_attempt=1, execution_mode='worker', status='streaming')
    db.add(turn)
    base = dict(eventId='generation:7', eventKind='GENERATION_TERMINAL', schemaVersion=1,
        ownerId=str(identity.member_id), runId=identity.run_id, characterUid=str(completion.characterUid),
        chapterUid=str(identity.stage_uid), stateVersion=1, committedAt='2026-09-09T00:00:00Z',
        jobId='job-1', attempt=1, turnNo=1, terminalEventId='7', outcome='READY', segmentCount=1,
        canonicalResultRef=dict(ownerId=str(identity.member_id), runId=identity.run_id,
            jobId='job-1', attempt=1, terminalEventId='7'))
    state = state_event(base, status='COMPLETED', used=1)
    assert await apply_run_event(db, state) == ApplyOutcome.DEFERRED
    claim, _ = await lifecycle.claim_completion(db, event=completion, now=NOW + timedelta(seconds=4), lease_seconds=90)
    assert await lifecycle.apply_completion(db, claim=claim, event=completion, now=NOW + timedelta(seconds=5)) == 'deferred'
    await db.commit()
    run = await db.get(ChatRunFinalization, identity.run_id)
    assert call.status == 'active' and run.settlement is None
    assert run.lifecycle_applied_at is None and run.lifecycle_ack_pending_token is None
    assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == 0
    assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 0

    assert await apply_run_event(db, RunEventV1.parse(signed(base))) == ApplyOutcome.APPLIED
    assert await apply_run_event(db, state) == ApplyOutcome.APPLIED
    await db.commit()
    claim, _ = await lifecycle.claim_completion(db, event=completion, now=NOW + timedelta(seconds=6), lease_seconds=90)
    assert await lifecycle.apply_completion(db, claim=claim, event=completion, now=NOW + timedelta(seconds=7)) == 'succeeded'
    await db.commit()
    assert call.status == 'ended'
    assert run.lifecycle_ack_pending_token == completion.claimToken
    assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == 1
    assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 3
    claim, applied = await lifecycle.claim_completion(db, event=completion, now=NOW + timedelta(seconds=8), lease_seconds=90)
    assert claim is None and applied
    assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == 1
