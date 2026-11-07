"""Independent PostgreSQL connections for session binding and lifecycle races."""

import asyncio
from uuid import UUID

import pytest
from sqlalchemy import select, text

from app.models import (
    CallFinalizationIntent,
    Character,
    CharacterVoice,
    CharacterVoiceLanguage,
    CharacterStage,
    ChattingHistory,
    MemberStageSettlement,
    Member,
)
from app.services.character import chat_svc
from app.services.conversation import (
    call_session as s,
)
from app.services.conversation import (
    finalization as f,
)
from app.services.conversation import (
    finalization_worker as w,
)
from tests.integration.test_call_finalization_postgres import pg_factory as _pg_factory
from tests.services.test_call_session import unbound
from tests.chat_clients import make_chat, same_chat

pg_factory = _pg_factory
pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("preferred_locale, locale, voice_id", [
    ("ko-KR", "ko", "61a12029-bc92-4753-97b5-1eb3c71b962c"),
    ("hi-IN", "hi", "33333333-3333-4333-8333-333333333333"),
])
async def test_opening_and_message_observe_one_fixed_call_session(
    pg_factory, monkeypatch, preferred_locale, locale, voice_id,
):
    import app.db.session

    monkeypatch.setattr(app.db.session, "AsyncSessionLocal", pg_factory)
    async with pg_factory() as db:
        _, identity, call, request = await unbound(db)
        (await db.get(Member, identity.member_id)).preferred_locale = preferred_locale
        bundle = CharacterVoice(name="test", languages=[
            CharacterVoiceLanguage(language=locale, voice_id=UUID(voice_id)),
        ])
        db.add(bundle)
        await db.flush()
        (await db.get(Character, identity.character_id)).voice_id = bundle.id
        await db.commit()
    started, release = asyncio.Event(), asyncio.Event()
    sent = []

    class Response:
        status_code = 201

        def json(self):
            return {"runId": identity.run_id}

    class Rest:
        configured = True
        session_path = staticmethod(chat_svc.ChatSvcRest.session_path)

        async def post(self, path, **kwargs):
            sent.append((path, kwargs))
            started.set()
            await release.wait()
            return Response()

    async def resolve(*args):
        return identity

    async def usable(*args, **kwargs):
        return True

    chat = same_chat(Rest())
    monkeypatch.setattr(chat_svc, "resolve_run_identity", resolve)
    monkeypatch.setattr(chat_svc, "_is_usable", usable)
    runner = w.FinalizationWorker(pg_factory, chat, poll_seconds=0.01)
    runner.start()
    try:
        first = asyncio.create_task(
            chat_svc.ensure_run_for_call(
                chat,
                identity.member_id,
                identity.character_id,
                request["character_uid"],
                call.id,
            )
        )
        await asyncio.wait_for(started.wait(), 2)
        second = asyncio.create_task(
            chat_svc.ensure_run_for_call(
                chat,
                identity.member_id,
                identity.character_id,
                request["character_uid"],
                call.id,
            )
        )
        release.set()
        assert await asyncio.wait_for(asyncio.gather(first, second), 3) == [
            identity.run_id,
            identity.run_id,
        ]
        assert (
            await chat_svc.ensure_run_for_call(
                chat,
                identity.member_id,
                identity.character_id,
                request["character_uid"],
                call.id,
            )
            == identity.run_id
        )
    finally:
        await runner.stop()
    assert len(sent) == 1
    assert sent[0][1]["json"]["locale"] == locale
    assert sent[0][1]["json"]["voiceId"] == voice_id
    async with pg_factory() as db:
        intent = await db.get(CallFinalizationIntent, call.id)
        assert intent.run_id == identity.run_id and intent.session_attempt_count == 1


async def test_expired_prebind_attempt_replays_original_request_and_end_without_client(
    pg_factory, monkeypatch
):
    async with pg_factory() as db:
        _, identity, call, request = await unbound(db)
        stage = await db.scalar(
            select(CharacterStage).where(CharacterStage.stage_uid == identity.stage_uid)
        )
        stage.mode, stage.turn_limit = "FREE_CHAT", None
        await s.prepare_call_session_request(db, call_id=call.id, request=request)
        claim = await s.claim_due_call_session(db, now=w.now(), lease_seconds=90)
        await db.commit()
    # The remote creation succeeded, but the owner disappeared before local bind.
    async with pg_factory() as db:
        await f.request_call_end(
            db, member_id=identity.member_id, call_id=call.id, now=w.now()
        )
        await db.execute(
            text(
                "UPDATE call_finalization_intent SET session_claim_until=clock_timestamp()-interval '1 second' WHERE call_id=:id"
            ),
            {"id": call.id},
        )
        await db.commit()
    sent, closed = [], []

    class Response:
        status_code = 200

        def json(self):
            return {"runId": identity.run_id}

    class Rest:
        configured = True
        session_path = staticmethod(chat_svc.ChatSvcRest.session_path)

        async def post(self, path, **kwargs):
            sent.append((path, kwargs))
            return Response()

    async def resolve(*args):
        return identity

    async def close(chat, mid, rid):
        closed.append(rid)
        return True

    async def read(*args, **kwargs):
        return {
            "runId": identity.run_id,
            "characterUid": request["character_uid"],
            "chapterUid": str(identity.stage_uid),
            "chapter": {
                "status": "COMPLETED" if closed else "ACTIVE",
                "turnLimit": None,
            },
            "turn": {"used": 12, "remaining": None},
        }

    chat = same_chat(Rest())
    monkeypatch.setattr(chat_svc, "resolve_run_identity", resolve)
    monkeypatch.setattr(chat_svc, "_run_body", read)
    monkeypatch.setattr(chat_svc, "close_run_on_exit", close)
    assert await w.run_one_due(chat, pg_factory)
    async with pg_factory() as db:
        assert not await s.finish_call_session_bind(
            db, claim=claim, identity=identity, now=w.now()
        )
    assert await w.run_one_due(chat, pg_factory)
    async with pg_factory() as db:
        intent = await db.get(CallFinalizationIntent, call.id)
        assert intent.completed_at and intent.run_id == identity.run_id
        assert intent.session_attempt_count == 2
        assert (
            len(
                list(
                    await db.scalars(
                        select(ChattingHistory).where(
                            ChattingHistory.message_type == "call_end"
                        )
                    )
                )
            )
            == 1
        )
        assert not list(await db.scalars(select(MemberStageSettlement)))
    assert sent[0][1]["json"] == claim.request["body"]
    assert sent[0][1]["extra_headers"]["Idempotency-Key"] == claim.idempotency_key
    assert closed == [identity.run_id]


async def test_session_claim_skip_locked_and_end_before_claim(pg_factory):
    async with pg_factory() as db:
        _, identity, call, request = await unbound(db)
        await s.prepare_call_session_request(db, call_id=call.id, request=request)
        await db.commit()
    async with pg_factory() as first:
        assert await s.claim_due_call_session(first, now=w.now(), lease_seconds=90)
        async with pg_factory() as second:
            assert (
                await s.claim_due_call_session(second, now=w.now(), lease_seconds=90)
                is None
            )
        await first.rollback()
    async with pg_factory() as db:
        state = await f.request_call_end(
            db, member_id=identity.member_id, call_id=call.id, now=w.now()
        )
        await db.commit()
        assert state.completed
    async with pg_factory() as db:
        assert await s.claim_due_call_session(db, now=w.now(), lease_seconds=90) is None
        assert (
            await db.get(CallFinalizationIntent, call.id)
        ).session_attempt_count == 0


@pytest.mark.parametrize("preferred_locale, locale, voice_id", [
    ("ko-KR", "ko", "61a12029-bc92-4753-97b5-1eb3c71b962c"),
    ("en-US", "en", "7c1f8f3e-2a6b-4d1c-9e5f-0b2a4c6d8e10"),
    ("ja-JP", "ja", "22222222-2222-4222-8222-222222222222"),
    ("hi-IN", "hi", "33333333-3333-4333-8333-333333333333"),
])
async def test_process_exit_after_session_response_recovers_without_http_waiter(
    pg_factory, monkeypatch, tmp_path, preferred_locale, locale, voice_id,
):
    import json
    import os
    import sys
    from app.services.character.voice_lookup import resolve_call_voice

    async with pg_factory() as db:
        _, identity, call, request = await unbound(db)
        (await db.get(Member, identity.member_id)).preferred_locale = preferred_locale
        bundle = CharacterVoice(name="test", languages=[
            CharacterVoiceLanguage(language=locale, voice_id=UUID(voice_id)),
        ])
        db.add(bundle)
        await db.flush()
        (await db.get(Character, identity.character_id)).voice_id = bundle.id
        voice = await resolve_call_voice(
            db, member_id=identity.member_id, character_id=identity.character_id,
        )
        request["body"].update(voice.session_fields())
        await s.prepare_call_session_request(db, call_id=call.id, request=request)
        schema = await db.scalar(text("SELECT current_schema()"))
        await db.commit()
    receipt = tmp_path / "remote-session.json"
    script = """
import asyncio, json, os
from pathlib import Path
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
import app.models
from app.config import Settings
Settings.model_config["env_file"] = None
from app.services.character import chat_svc
from app.services.character.chat_svc_http import ChatSvcClients
from app.services.conversation.finalization_worker import run_one_due
class Rest:
    session_path = staticmethod(chat_svc.ChatSvcRest.session_path)
    async def post(self, path, **kwargs):
        Path(os.environ["TEST_SESSION_RECEIPT"]).write_text(json.dumps(kwargs))
        os._exit(17)
chat = ChatSvcClients(lookup=Rest(), turn=Rest(), aside=Rest(), recovery=Rest())
async def main():
    engine = create_async_engine(os.environ["TEST_SESSION_URL"], connect_args={"server_settings": {"search_path": os.environ["TEST_SESSION_SCHEMA"]}})
    await run_one_due(chat, async_sessionmaker(engine, expire_on_commit=False))
asyncio.run(main())
"""
    env = dict(
        os.environ,
        TEST_SESSION_URL=pg_factory.kw["bind"].url.render_as_string(
            hide_password=False
        ),
        TEST_SESSION_SCHEMA=schema,
        TEST_SESSION_RECEIPT=str(receipt),
    )
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        script,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    await asyncio.wait_for(child.communicate(), 10)
    assert child.returncode == 17
    original = json.loads(receipt.read_text())
    async with pg_factory() as db:
        intent = await db.get(CallFinalizationIntent, call.id)
        assert intent.run_id is None and intent.session_requested_at is not None
        (await db.get(Member, identity.member_id)).preferred_locale = "en-US" if locale != "en" else "hi-IN"
        (await db.get(CharacterVoiceLanguage, bundle.languages[0].id)).voice_id = UUID("44444444-4444-4444-8444-444444444444")
        await db.execute(
            text(
                "UPDATE call_finalization_intent SET session_claim_until=clock_timestamp()-interval '1 second' WHERE call_id=:id"
            ),
            {"id": call.id},
        )
        await db.commit()
    sent = []

    class Response:
        status_code = 200

        def json(self):
            return {"runId": identity.run_id}

    class Rest:
        session_path = staticmethod(chat_svc.ChatSvcRest.session_path)

        async def post(self, path, **kwargs):
            sent.append(kwargs)
            return Response()

    async def resolve(*args):
        return identity

    chat = same_chat(Rest())
    monkeypatch.setattr(chat_svc, "resolve_run_identity", resolve)
    assert await w.run_one_due(chat, pg_factory)
    assert sent == [original]
    assert sent[0]["json"]["locale"] == locale
    assert sent[0]["json"]["voiceId"] == voice_id
    async with pg_factory() as db:
        assert (await db.get(CallFinalizationIntent, call.id)).run_id == identity.run_id


async def test_free_chat_end_waits_for_committed_source_reference_before_marker(
    pg_factory, monkeypatch
):
    from app.models import ChatStreamTurn, ChattingRoom
    from app.services.chat_stream.ledger import ChatStreamLedger

    async with pg_factory() as db:
        _, identity, call, request = await unbound(db)
        stage = await db.scalar(
            select(CharacterStage).where(CharacterStage.stage_uid == identity.stage_uid)
        )
        stage.mode, stage.turn_limit = "FREE_CHAT", None
        await f.bind_call_run(db, call_id=call.id, identity=identity)
        room = await db.scalar(select(ChattingRoom))
        admitted = await ChatStreamLedger.admit(
            db,
            member_id=identity.member_id,
            character_id=identity.character_id,
            chatting_room_id=room.id,
            client_message_id="last-committed",
            user_message="hello",
        )
        await f.bind_admitted_run(db, turn_id=admitted.turn.id, identity=identity)
        turn_id = admitted.turn.id
        await f.request_call_end(
            db, member_id=identity.member_id, call_id=call.id, now=w.now()
        )
        await db.commit()
    entered, release = asyncio.Event(), asyncio.Event()

    async def read(*args, **kwargs):
        return {
            "runId": identity.run_id,
            "characterUid": request["character_uid"],
            "chapterUid": str(identity.stage_uid),
            "chapter": {"status": "COMPLETED", "turnLimit": None},
            "turn": {"used": 12, "remaining": None},
        }

    async def generation_result(*args):
        entered.set()
        await release.wait()
        return 200, {
            "runId": identity.run_id,
            "clientMessageId": "last-committed",
            "generationJobId": "last-job",
            "turnNo": 12,
            "attempt": 1,
            "executionMode": "inline",
            "status": "ready",
            "userMessage": "hello",
            "terminal": {
                "eventId": 2,
                "eventType": "output_ready",
                "occurredAt": w.now().isoformat(),
                "data": {
                    "turnNo": 12,
                    "segments": [{"segmentId": "last-segment", "text": "reply"}],
                },
            },
        }

    monkeypatch.setattr(chat_svc, "_run_body", read)
    monkeypatch.setattr(chat_svc, "generation_result", generation_result)
    processing = asyncio.create_task(w.run_one_due(make_chat(), pg_factory))
    await asyncio.wait_for(entered.wait(), 2)
    async with pg_factory() as db:
        assert (await db.get(CallFinalizationIntent, call.id)).completed_at is None
        assert not list(await db.scalars(select(ChattingHistory)))
    release.set()
    assert await asyncio.wait_for(processing, 2)
    async with pg_factory() as db:
        assert (await db.get(CallFinalizationIntent, call.id)).completed_at is not None
        assert (await db.get(ChatStreamTurn, turn_id)).status == "completed"
        histories = list(
            await db.scalars(select(ChattingHistory).order_by(ChattingHistory.id))
        )
        assert [row.message_type for row in histories] == ["text", "text", "call_end"]
        assert [row.chat_stream_turn_id for row in histories] == [
            turn_id,
            turn_id,
            None,
        ]
        assert all(row.content is None for row in histories)
