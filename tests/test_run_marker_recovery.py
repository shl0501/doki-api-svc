from app.models import ChatStreamTurn
from app.services.character.chat_svc_events import RunEventV1
from app.services.conversation.run_event_application import apply_run_event
from tests.test_run_event_application import maker, seed_event, signed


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
