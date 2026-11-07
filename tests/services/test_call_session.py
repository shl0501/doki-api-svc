import uuid
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models import (
    CallFinalizationIntent,
    Character,
    ChatRunFinalization,
)
from tests.services.test_call_finalization import NOW, seed
from tests.chat_clients import make_chat, same_chat

pytestmark = pytest.mark.asyncio


async def unbound(db):
    f, identity, call = await seed(db)
    intent = await db.get(CallFinalizationIntent, call.id)
    intent.run_id = None
    await db.flush()
    request = {
        "version": 1,
        "member_id": identity.member_id,
        "character_id": identity.character_id,
        "character_uid": str(
            (await db.get(Character, identity.character_id)).character_uid
        ),
        "stage_uid": str(identity.stage_uid),
        "body": {"voiceId": str(uuid.uuid4()), "locale": "ko", "userDisplayName": "original"},
    }
    return f, identity, call, request


async def test_call_session_request_and_key_are_fixed_across_retries(db):
    from app.services.conversation import call_session as s

    _, identity, call, request = await unbound(db)
    await s.prepare_call_session_request(db, call_id=call.id, request=request)
    first = await s.claim_due_call_session(db, now=NOW, lease_seconds=90)
    await s.record_call_session_retry(
        db, claim=first, error_code="SESSION_UNAVAILABLE", now=NOW
    )
    await s.prepare_call_session_request(
        db, call_id=call.id, request={**request, "body": {"userDisplayName": "changed"}}
    )
    assert await s.claim_due_call_session(db, now=NOW, lease_seconds=90) is None
    second = await s.claim_due_call_session(
        db, now=NOW + timedelta(seconds=1), lease_seconds=90
    )
    assert second.request == first.request == request
    assert second.idempotency_key == first.idempotency_key
    assert second.failure_count == 1 and second.attempt_count == 2
    assert await s.finish_call_session_bind(
        db, claim=second, identity=identity, now=NOW + timedelta(seconds=2)
    )
    assert (await db.get(CallFinalizationIntent, call.id)).run_id == identity.run_id
    assert (
        await s.claim_due_call_session(
            db, now=NOW + timedelta(seconds=100), lease_seconds=90
        )
        is None
    )


@pytest.mark.parametrize("locale", [None, "ko", "en", "ja", "hi"])
async def test_call_session_accepts_supported_and_legacy_locale_bodies(db, locale):
    from app.services.conversation import call_session as s

    _, _, call, request = await unbound(db)
    if locale is None:
        request["body"].pop("locale")
    else:
        request["body"]["locale"] = locale
    await s.prepare_call_session_request(db, call_id=call.id, request=request)
    claim = await s.claim_due_call_session(db, now=NOW, lease_seconds=90)
    assert claim.request == request


@pytest.mark.parametrize("locale", [None, "hi-IN", "HI", "fr", ""])
async def test_call_session_rejects_invalid_explicit_locale(db, locale):
    from app.services.conversation import call_session as s

    _, _, call, request = await unbound(db)
    request["body"]["locale"] = locale
    with pytest.raises(ValueError, match="CALL_SESSION_REQUEST_INVALID"):
        await s.prepare_call_session_request(db, call_id=call.id, request=request)
    assert (await db.get(CallFinalizationIntent, call.id)).session_request is None


async def test_expired_session_claim_cannot_bind_or_release_replacement(db):
    from app.services.conversation import call_session as s

    _, identity, call, request = await unbound(db)
    await s.prepare_call_session_request(db, call_id=call.id, request=request)
    first = await s.claim_due_call_session(db, now=NOW, lease_seconds=1)
    second = await s.claim_due_call_session(
        db, now=NOW + timedelta(seconds=2), lease_seconds=90
    )
    assert not await s.finish_call_session_bind(
        db, claim=first, identity=identity, now=NOW + timedelta(seconds=3)
    )
    assert not await s.record_call_session_retry(
        db, claim=first, error_code="OLD", now=NOW + timedelta(seconds=3)
    )
    intent = await db.get(CallFinalizationIntent, call.id)
    assert intent.session_claim_token == second.lease_token and intent.run_id is None


async def test_end_before_session_claim_completes_without_remote_run(db):
    from app.services.conversation import call_session as s

    f, identity, call, request = await unbound(db)
    await s.prepare_call_session_request(db, call_id=call.id, request=request)
    state = await f.request_call_end(
        db, member_id=identity.member_id, call_id=call.id, now=NOW
    )
    assert state.completed and state.run_id is None
    assert await s.claim_due_call_session(db, now=NOW, lease_seconds=90) is None
    with pytest.raises(Exception) as error:
        await s.prepare_call_session_request(db, call_id=call.id, request=request)
    assert getattr(error.value, "status_code", None) == 409


async def test_end_after_session_claim_preserves_recovery_and_closes_same_run(db):
    from app.services.conversation import call_session as s

    f, identity, call, request = await unbound(db)
    await s.prepare_call_session_request(db, call_id=call.id, request=request)
    claim = await s.claim_due_call_session(db, now=NOW, lease_seconds=90)
    state = await f.request_call_end(
        db, member_id=identity.member_id, call_id=call.id, now=NOW
    )
    assert not state.completed
    intent = await db.get(CallFinalizationIntent, call.id)
    assert intent.end_reason == "USER_END" and intent.end_requested_at is not None
    assert await s.finish_call_session_bind(
        db, claim=claim, identity=identity, now=NOW + timedelta(seconds=1)
    )
    run = await db.get(ChatRunFinalization, identity.run_id)
    assert run.force_finalize and run.state == "pending"


@pytest.mark.parametrize("preferred_locale, locale", [
    ("ko-KR", "ko"), ("en-US", "en"), ("ja-JP", "ja"), ("hi-IN", "hi"),
])
async def test_runner_recovers_fixed_session_after_response_loss_without_request(
    db_session_factory, monkeypatch, preferred_locale, locale,
):
    from app.models import CharacterVoice, CharacterVoiceLanguage, Member
    from app.services.character import chat_svc
    from app.services.character.voice_lookup import resolve_call_voice
    from app.services.conversation import call_session as s
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        _, identity, call, request = await unbound(db)
        member = await db.get(Member, identity.member_id)
        member.preferred_locale = preferred_locale
        voice_id = uuid.uuid4()
        bundle = CharacterVoice(name="test", languages=[
            CharacterVoiceLanguage(language=locale, voice_id=voice_id),
        ])
        db.add(bundle)
        await db.flush()
        (await db.get(Character, identity.character_id)).voice_id = bundle.id
        voice = await resolve_call_voice(db, member_id=identity.member_id, character_id=identity.character_id)
        request["body"].update(voice.session_fields())
        await s.prepare_call_session_request(db, call_id=call.id, request=request)
        await db.commit()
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
            return None if len(sent) == 1 else Response()

    chat = same_chat(Rest())

    async def resolve(*args):
        return identity

    monkeypatch.setattr(chat_svc, "resolve_run_identity", resolve)
    assert await w.run_one_due(chat, db_session_factory)
    async with db_session_factory() as db:
        intent = await db.get(CallFinalizationIntent, call.id)
        assert intent.run_id is None and intent.session_failure_count == 1
        # 이후 계정 설정과 Voice 매핑이 바뀌어도 저장한 요청으로 복구한다.
        (await db.get(Member, identity.member_id)).preferred_locale = "en-US" if locale != "en" else "hi-IN"
        (await db.get(CharacterVoiceLanguage, bundle.languages[0].id)).voice_id = uuid.uuid4()
        intent.session_available_at = NOW - timedelta(days=10000)
        await db.commit()
    assert await w.run_one_due(chat, db_session_factory)
    async with db_session_factory() as db:
        assert (await db.get(CallFinalizationIntent, call.id)).run_id == identity.run_id
    assert sent[0] == sent[1]
    assert sent[1][1]["json"]["locale"] == locale
    assert sent[1][1]["json"]["voiceId"] == str(voice_id)


async def test_unbound_legacy_dialogue_requires_recovery_instead_of_new_session(db):
    from app.models import ChattingHistory, ChattingRoom
    from app.services.conversation import call_session as s

    f, identity, call, request = await unbound(db)
    room = await db.scalar(select(ChattingRoom))
    db.add(
        ChattingHistory(
            chatting_room_id=room.id,
            video_chatting_id=call.id,
            sender_type="user",
            message_type="text",
            content="legacy dialogue",
        )
    )
    await db.flush()
    await s.prepare_call_session_request(db, call_id=call.id, request=request)
    intent = await db.get(CallFinalizationIntent, call.id)
    assert (
        intent.session_request is None
        and intent.session_last_error_code == "LEGACY_SESSION_RECOVERY_REQUIRED"
    )
    state = await f.request_call_end(
        db, member_id=identity.member_id, call_id=call.id, now=NOW
    )
    assert not state.completed and intent.end_reason == "USER_END"


async def test_a_call_targeted_claim_takes_only_its_own_due_session(db):
    from app.services.conversation import call_session as s

    _, identity, call, request = await unbound(db)
    await s.prepare_call_session_request(db, call_id=call.id, request=request)

    # Another call's id takes nothing, and leaves this one due.
    assert await s.claim_due_call_session(
        db, now=NOW, lease_seconds=90, call_id=call.id + 1000
    ) is None
    own = await s.claim_due_call_session(db, now=NOW, lease_seconds=90, call_id=call.id)
    assert own is not None and own.call_id == call.id
    # Leased now, so neither the targeted nor the untargeted claim sees it.
    assert await s.claim_due_call_session(db, now=NOW, lease_seconds=90, call_id=call.id) is None
    assert await s.claim_due_call_session(db, now=NOW, lease_seconds=90) is None


async def test_the_requester_dispatches_its_own_session_before_any_consumer(
    db_session_factory, monkeypatch
):
    """dispatch_inline opens the session on the request's own pass.

    The command stays durable: a consumer pass afterwards finds nothing due.
    """
    from app.services.character import chat_svc
    from app.services.conversation import call_session as s
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        _, identity, call, request = await unbound(db)
        await s.prepare_call_session_request(db, call_id=call.id, request=request)
        await db.commit()

    class Response:
        status_code = 201

        def json(self):
            return {"runId": identity.run_id}

    class Rest:
        configured = True
        session_path = staticmethod(chat_svc.ChatSvcRest.session_path)

        async def post(self, path, **kwargs):
            return Response()

    chat = same_chat(Rest())

    async def resolve(*args):
        return identity

    monkeypatch.setattr(chat_svc, "resolve_run_identity", resolve)
    assert await w.dispatch_inline(chat, db_session_factory, call_id=call.id)
    async with db_session_factory() as db:
        assert (await db.get(CallFinalizationIntent, call.id)).run_id == identity.run_id
    assert not await w.run_one_due(chat, db_session_factory)


async def test_inline_dispatch_can_be_switched_off(db_session_factory, monkeypatch):
    from app.config import get_settings
    from app.services.conversation import call_session as s
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        _, identity, call, request = await unbound(db)
        await s.prepare_call_session_request(db, call_id=call.id, request=request)
        await db.commit()
    monkeypatch.setattr(get_settings(), "chat_inline_dispatch_enabled", False)
    assert not await w.dispatch_inline(make_chat(), db_session_factory, call_id=call.id)
    async with db_session_factory() as db:
        intent = await db.get(CallFinalizationIntent, call.id)
        assert intent.run_id is None and intent.session_claim_token is None


async def test_abandon_during_session_creation_blocks_reentry_until_pinned_cleanup(
    db_session_factory, monkeypatch
):
    from app.services.conversation import (
        call_session as s,
        service,
        finalization_worker as w,
    )

    async with db_session_factory() as db:
        _, identity, call, request = await unbound(db)
        await s.prepare_call_session_request(db, call_id=call.id, request=request)
        claim = await s.claim_due_call_session(db, now=NOW, lease_seconds=90)
        await db.commit()
        await service.abandon_call(db, member_id=identity.member_id, call_id=call.id)
    assert not await w.wait_for_pair(
        db_session_factory,
        member_id=identity.member_id,
        character_id=identity.character_id,
        timeout_seconds=0,
    )
    async with db_session_factory() as db:
        intent = await db.get(CallFinalizationIntent, call.id)
        assert intent.end_reason == "ABANDONED_REENTRY"
        assert await s.finish_call_session_bind(
            db, claim=claim, identity=identity, now=NOW + timedelta(seconds=1)
        )
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.close_without_settlement and not job.force_finalize
        await db.commit()
    assert not await w.wait_for_pair(
        db_session_factory,
        member_id=identity.member_id,
        character_id=identity.character_id,
        timeout_seconds=0,
    )


async def test_abandon_before_session_claim_prevents_remote_creation(db):
    from app.services.conversation import call_session as s, service

    _, identity, call, request = await unbound(db)
    await s.prepare_call_session_request(db, call_id=call.id, request=request)
    await db.commit()
    await service.abandon_call(db, member_id=identity.member_id, call_id=call.id)
    assert await s.claim_due_call_session(db, now=NOW, lease_seconds=90) is None


async def _send_session(db_session_factory, monkeypatch, *, claim, status, error):
    import httpx

    from app.services.character import chat_svc
    from app.services.conversation import finalization_worker as w

    class Rest:
        session_path = staticmethod(chat_svc.ChatSvcRest.session_path)

        async def post(self, path, **kwargs):
            return httpx.Response(status, json={"detail": {"error": error}})

    chat = same_chat(Rest())
    return await w.process_call_session(chat, db_session_factory, claim)


@pytest.mark.parametrize("end_first", [False, True])
async def test_rejected_session_closes_its_call_and_is_never_sent_again(
    db_session_factory, monkeypatch, end_first
):
    from app.models import VideoChatting
    from app.services.conversation import call_session as s
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, call, request = await unbound(db)
        await s.prepare_call_session_request(db, call_id=call.id, request=request)
        claim = await s.claim_due_call_session(db, now=w.now(), lease_seconds=90)
        if end_first:
            state = await f.request_call_end(
                db, member_id=identity.member_id, call_id=call.id, now=NOW
            )
            assert not state.completed
        await db.commit()
    assert await _send_session(
        db_session_factory, monkeypatch, claim=claim, status=409,
        error={"code": "LOCALE_NOT_AVAILABLE", "retryable": False},
    )
    async with db_session_factory() as db:
        intent = await db.get(CallFinalizationIntent, call.id)
        assert intent.run_id is None and intent.completed_at is not None
        assert intent.session_last_error_code == "LOCALE_NOT_AVAILABLE"
        assert intent.session_claim_token is None
        assert (await db.get(VideoChatting, call.id)).status == "ended"
        assert await s.claim_due_call_session(
            db, now=w.now() + timedelta(days=1), lease_seconds=90
        ) is None


async def test_chat_retryable_4xx_keeps_the_session_due(db_session_factory, monkeypatch):
    from app.models import VideoChatting
    from app.services.conversation import call_session as s
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        _, identity, call, request = await unbound(db)
        await s.prepare_call_session_request(db, call_id=call.id, request=request)
        claim = await s.claim_due_call_session(db, now=w.now(), lease_seconds=90)
        await db.commit()
    assert await _send_session(
        db_session_factory, monkeypatch, claim=claim, status=429,
        error={"code": "GENERATION_CAPACITY_EXCEEDED", "retryable": True},
    )
    async with db_session_factory() as db:
        intent = await db.get(CallFinalizationIntent, call.id)
        assert intent.completed_at is None and intent.session_failure_count == 1
        assert intent.session_last_error_code == "SESSION_UNAVAILABLE"
        assert (await db.get(VideoChatting, call.id)).status == "active"
        assert await s.claim_due_call_session(
            db, now=w.now() + timedelta(days=1), lease_seconds=90
        ) is not None
