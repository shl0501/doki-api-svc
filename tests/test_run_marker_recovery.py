from app.models import ChatStreamTurn
from app.services.character.chat_svc_events import RunEventV1
from app.services.conversation.run_event_application import apply_run_event
from tests.test_run_event_application import maker, seed_event, signed
from tests.chat_clients import make_chat


async def test_exact_marker_backfill_is_bounded_restartable_and_idempotent(maker):
    from app.services.conversation.run_marker_recovery import backfill_committed_markers
    first_id, base = await seed_event(maker)
    async with maker() as db:
        first = await db.get(ChatStreamTurn, first_id)
        await apply_run_event(db, RunEventV1.parse(base))
        first.committed_turn_no = None
        for number in range(2, 6):
            turn = ChatStreamTurn(id=f'legacy-{number}', member_id=first.member_id,
                character_id=first.character_id, chatting_room_id=first.chatting_room_id,
                client_message_id=f'client-{number}', user_message='', chat_svc_run_id=base['runId'],
                generation_job_id=f'job-{number}', generation_attempt=1, execution_mode='worker', status='streaming')
            db.add(turn)
            data = dict(base, eventId=f'generation:{number+7}', jobId=f'job-{number}',
                terminalEventId=str(number+7), turnNo=number)
            data['canonicalResultRef'] = dict(base['canonicalResultRef'], jobId=data['jobId'], terminalEventId=data['terminalEventId'])
            await apply_run_event(db, RunEventV1.parse(signed(data)))
            turn.committed_turn_no = None
        await db.commit()
    async with maker() as db:
        count, cursor = await backfill_committed_markers(db, base['runId'], limit=2)
        assert count == 2 and cursor is not None
        await db.rollback()  # A lost batch does not advance durable state.
    async with maker() as db:
        assert (await backfill_committed_markers(db, base['runId'], limit=2))[0] == 2
        await db.commit()
    # Restart without a saved cursor visits only remaining NULL markers.
    async with maker() as db:
        count, cursor = await backfill_committed_markers(db, base['runId'], limit=2)
        assert count == 2
        await db.commit()
    async with maker() as db:
        assert (await backfill_committed_markers(db, base['runId'], limit=2, after_id=cursor))[0] == 1
        await db.commit()
        assert await backfill_committed_markers(db, base['runId'], limit=2) == (0, None)


async def test_legacy_marker_recovery_uses_exact_batch_and_preserves_history(maker, monkeypatch):
    from sqlalchemy import delete, select
    from app.models import ChattingHistory
    from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt
    from app.services.conversation import run_marker_recovery as recovery
    from app.services.character.chat_svc_batch import CanonicalGenerationResult
    turn_id, base = await seed_event(maker)
    async with maker() as db:
        await apply_run_event(db, RunEventV1.parse(base))
        turn = await db.get(ChatStreamTurn, turn_id)
        user_message = "안녕"
        turn.committed_turn_no = None
        await db.execute(delete(ChatRunEventReceipt))
        await db.commit()
        old_ids = list(await db.scalars(select(ChattingHistory.id).order_by(ChattingHistory.id)))
    calls = []
    async def batch(chat, refs, *, member_id, timeout=None, rest=None):
        # 기동 복구의 batchGet 은 복구 시한의 클라이언트로 보낸다(ADR-0035 X3).
        assert timeout is None and rest is chat.recovery
        calls.append(refs)
        ref = refs[0]
        body = dict(runId=ref.run_id, clientMessageId=ref.client_message_id,
            generationJobId=ref.generation_job_id, attempt=ref.attempt, turnNo=1,
            executionMode=ref.execution_mode.value, status='ready', userMessage=user_message,
            terminal=dict(eventId=ref.terminal_event_id, eventType='output_ready', occurredAt=base['committedAt'],
                data={'segments': [{'segmentId': 'a', 'text': 'first'}, {'segmentId': 'b', 'text': 'second'}]}))
        return (CanonicalGenerationResult(ref, body),)
    monkeypatch.setattr(recovery.chat_svc, 'batch_generation_results', batch)
    from types import SimpleNamespace
    from app.services.conversation import finalization_worker as worker
    wakes = []
    monkeypatch.setattr(worker, '_worker_for', lambda factory:
        SimpleNamespace(wake_completions=lambda: wakes.append(factory)) if factory is maker else None)
    assert await recovery.recover_legacy_markers(make_chat(), maker, limit=1) == 1
    assert wakes == [maker]
    assert await recovery.recover_legacy_markers(make_chat(), maker, limit=1) == 0
    assert len(calls) == 1
    async with maker() as db:
        assert (await db.get(ChatStreamTurn, turn_id)).committed_turn_no == 1
        assert list(await db.scalars(select(ChattingHistory.id).order_by(ChattingHistory.id))) == old_ids
