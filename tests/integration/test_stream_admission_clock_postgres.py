"""Admission order comes from the shared DB, including old transactions."""

from datetime import datetime, timedelta

from sqlalchemy import event, func, select

from app.models.chatting import chat_stream_turn as turn_model
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.persistence import (
    TerminalPersistenceOutcome,
    persist_terminal_attempt,
)
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    NormalizedStreamFrame,
    StreamOperationKind,
)
from app.services.conversation.timeline import logical_time_sql
from tests.finalization_helpers import stub_run_identity
from tests.integration.test_call_finalization_postgres import pg_factory as pg_factory
from tests.test_opening_stream import _output_ready, _seed_room


async def test_admission_uses_db_insert_clock_despite_host_skew_and_old_transaction(
    pg_factory, monkeypatch,
):
    stub_run_identity(monkeypatch)
    member_id, character_id, room_id = await _seed_room(pg_factory)

    class FastHostClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(hours=6)

    class SlowHostClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) - timedelta(hours=6)

    inserts = []
    engine = pg_factory.kw["bind"].sync_engine

    def record_insert(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO chat_stream_turn "):
            inserts.append(statement)

    event.listen(engine, "before_cursor_execute", record_insert)
    try:
        # This independent transaction starts first but does not acquire the
        # pair lock or admit its message until the opening admission commits.
        async with pg_factory() as older_transaction:
            transaction_started = await older_transaction.scalar(select(func.now()))
            monkeypatch.setattr(turn_model, "datetime", FastHostClock)
            async with pg_factory() as first:
                opening = await ChatStreamLedger.admit(
                    first, member_id=member_id, character_id=character_id,
                    chatting_room_id=room_id, client_message_id="opening:db-clock",
                    user_message="", operation_kind=StreamOperationKind.OPENING,
                )
                opening_id = opening.turn.id
                opening_admitted = opening.turn.created_at
                await ChatStreamLedger.bind_run(first, turn_id=opening_id, run_id="run-1")
                await first.commit()

            opening_occurred = await older_transaction.scalar(select(func.clock_timestamp()))
            monkeypatch.setattr(turn_model, "datetime", SlowHostClock)
            message = await ChatStreamLedger.admit(
                older_transaction, member_id=member_id, character_id=character_id,
                chatting_room_id=room_id, client_message_id="message:db-clock",
                user_message="hello", operation_kind=StreamOperationKind.MESSAGE,
            )
            message_id = message.turn.id
            message_admitted = message.turn.created_at
            await ChatStreamLedger.bind_run(
                older_transaction, turn_id=message_id, run_id="run-1",
            )
            message_occurred = await older_transaction.scalar(select(func.clock_timestamp()))
            await older_transaction.commit()

        # Source dialogue arrives in order; only the API's finite opening read
        # is delayed. A host-skewed or transaction-start timestamp loses it.
        message_frame = NormalizedStreamFrame(
            raw=b"output", event="output_ready", event_id=4,
            generation_job_id="message-job", attempt=1, terminal=True,
            data={
                "generationJobId": "message-job", "turnNo": 1, "attempt": 1,
                "segments": [{"segmentId": "reply", "text": "canonical reply"}],
            },
        )
        assert (await persist_terminal_attempt(
            pg_factory, message_id, message_frame, occurred_at=message_occurred,
            run_id="run-1", execution_mode=GenerationExecutionMode.INLINE,
        )).persistence is TerminalPersistenceOutcome.NEW
        async with pg_factory() as check:
            latest = (await check.get(ChattingRoom, room_id)).last_chatting_id

        opening_frame = _output_ready("first greeting")
        opening_frame.data["source"] = "pinned"
        for outcome in (TerminalPersistenceOutcome.NEW, TerminalPersistenceOutcome.REPLAY):
            assert (await persist_terminal_attempt(
                pg_factory, opening_id, opening_frame, occurred_at=opening_occurred,
                run_id="run-1", execution_mode=GenerationExecutionMode.INLINE,
            )).persistence is outcome
            async with pg_factory() as check:
                rows = list(await check.scalars(
                    select(ChattingHistory).where(ChattingHistory.chatting_room_id == room_id)
                    .order_by(logical_time_sql(), ChattingHistory.id)
                ))
                assert [(row.chat_stream_turn_id, row.chat_segment_index) for row in rows] == [
                    (opening_id, 0), (message_id, -1), (message_id, 0),
                ]
                assert rows[0].occurred_at == opening_occurred
                assert (await check.get(ChattingRoom, room_id)).last_chatting_id == latest

        assert transaction_started < opening_admitted <= opening_occurred
        assert opening_occurred < message_admitted <= message_occurred
        assert len(inserts) == 2
        assert all("clock_timestamp()" in sql for sql in inserts)
        assert all("RETURNING chat_stream_turn.created_at" in sql for sql in inserts)
        async with pg_factory() as retry:
            replay = await ChatStreamLedger.admit(
                retry, member_id=member_id, character_id=character_id,
                chatting_room_id=room_id, client_message_id="opening:db-clock",
                user_message="", operation_kind=StreamOperationKind.OPENING,
            )
            assert not replay.created and replay.turn.created_at == opening_admitted
    finally:
        event.remove(engine, "before_cursor_execute", record_insert)
