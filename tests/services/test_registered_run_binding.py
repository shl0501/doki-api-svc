"""A validated immutable run identity is reused while lifecycle guards stay live."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from app.errors import DomainError
from sqlalchemy import select

from app.api.routes import conversation_stream as routes
from app.models import ChatRunFinalization, ChattingRoom
from app.services.character import chat_svc
from app.services.chat_stream.ledger import ChatStreamLedger
from tests.services.test_call_finalization import NOW, seed
from tests.chat_clients import make_chat

pytestmark = pytest.mark.asyncio


async def admitted(factory):
    async with factory() as db:
        f, identity, call = await seed(db)
        room = await db.scalar(select(ChattingRoom))
        result = await ChatStreamLedger.admit(
            db,
            member_id=identity.member_id,
            character_id=identity.character_id,
            chatting_room_id=room.id,
            client_message_id="new-message",
            user_message="hello",
        )
        await db.commit()
        return f, identity, call, routes._turn_binding(result.turn, created=True)


async def test_registered_binding_reuses_persisted_identity_without_remote_refetch(
    db_session_factory, monkeypatch
):
    _, identity, call, binding = await admitted(db_session_factory)
    monkeypatch.setattr(routes, "AsyncSessionLocal", db_session_factory)
    resolve = AsyncMock(
        side_effect=AssertionError("registered identity was fetched again")
    )
    monkeypatch.setattr(chat_svc, "resolve_run_identity", resolve)
    bound = await routes._bind_run(make_chat(), binding, run_id=identity.run_id)
    assert bound.run_id == identity.run_id and bound.video_chatting_id == call.id
    resolve.assert_not_awaited()
    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.stage_uid == identity.stage_uid


async def test_registered_binding_keeps_end_barrier(db_session_factory, monkeypatch):
    f, identity, call, binding = await admitted(db_session_factory)
    async with db_session_factory() as db:
        await f.request_call_end(
            db, member_id=identity.member_id, call_id=call.id, now=NOW
        )
        await db.commit()
    monkeypatch.setattr(routes, "AsyncSessionLocal", db_session_factory)
    monkeypatch.setattr(
        chat_svc, "resolve_run_identity", AsyncMock(return_value=identity)
    )
    with pytest.raises(DomainError) as error:
        await routes._bind_run(make_chat(), binding, run_id=identity.run_id)
    assert error.value.status_code == 409


async def test_registered_binding_rejects_wrong_owner_before_remote_read(
    db_session_factory, monkeypatch
):
    _, identity, _, binding = await admitted(db_session_factory)
    # Changing the detached request context must not relabel a registered run.
    monkeypatch.setattr(routes, "AsyncSessionLocal", db_session_factory)
    wrong = replace(identity, member_id=identity.member_id + 1)
    async with db_session_factory() as db:
        from app.models import Member

        db.add(Member(id=wrong.member_id, status="guest"))
        await db.flush()
        row = await db.get(ChatRunFinalization, identity.run_id)
        row.member_id = wrong.member_id
        await db.commit()
    resolver = AsyncMock(return_value=identity)
    monkeypatch.setattr(chat_svc, "resolve_run_identity", resolver)
    with pytest.raises(ValueError, match="RUN_IDENTITY_CONFLICT"):
        await routes._bind_run(make_chat(), binding, run_id=identity.run_id)
    resolver.assert_not_awaited()


async def test_unregistered_binding_still_validates_remote_identity(
    db_session_factory, monkeypatch
):
    chat = make_chat()
    _, identity, call, binding = await admitted(db_session_factory)
    async with db_session_factory() as db:
        from app.models import CallFinalizationIntent

        intent = await db.get(CallFinalizationIntent, call.id)
        intent.run_id = None
        await db.flush()
        await db.delete(await db.get(ChatRunFinalization, identity.run_id))
        await db.commit()
    monkeypatch.setattr(routes, "AsyncSessionLocal", db_session_factory)
    resolver = AsyncMock(return_value=identity)
    monkeypatch.setattr(chat_svc, "resolve_run_identity", resolver)
    bound = await routes._bind_run(chat, binding, run_id=identity.run_id)
    assert bound.run_id == identity.run_id
    resolver.assert_awaited_once_with(
        chat,
        identity.member_id, identity.character_id, identity.run_id
    )


# 기준값 없는 레거시 행 재조회 시나리오는 기준값 컬럼 은퇴로 제거했다.
@pytest.mark.parametrize("invalid", ["run", "character", "chapter", None])
async def test_bound_call_single_live_read_keeps_identity_checks(
    db_session_factory, monkeypatch, invalid
):
    import httpx

    from app.models import Character
    from tests.test_chat_svc import _injected

    _, identity, call, _ = await admitted(db_session_factory)
    async with db_session_factory() as db:
        character_uid = (await db.get(Character, identity.character_id)).character_uid
    body = {
        "runId": identity.run_id,
        "characterUid": str(character_uid),
        "chapterUid": str(identity.stage_uid),
        "chapter": {"status": "ACTIVE", "turnLimit": 10},
        "turn": {"used": 0, "remaining": 10},
        "messages": [],
    }
    if invalid in {"run", "character", "chapter"}:
        body[
            {"run": "runId", "character": "characterUid", "chapter": "chapterUid"}[
                invalid
            ]
        ] = "wrong"
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(200, json=body)

    client, rest = _injected(respond)
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", db_session_factory)
    try:
        from app.services.character.run_open import RunOpenReason, RunOpenRejected

        if invalid:
            # 확인하지 못한 run 은 생성을 받지 않는다. 이유를 모르므로 재시도 가능한 실패다.
            with pytest.raises(RunOpenRejected) as error:
                await chat_svc.ensure_run_for_call(
                    rest,
                    identity.member_id, identity.character_id, character_uid, call.id
                )
            assert error.value.reason is RunOpenReason.UPSTREAM_UNAVAILABLE
            assert error.value.run_id == identity.run_id
        else:
            result = await chat_svc.ensure_run_for_call(
                rest,
                identity.member_id, identity.character_id, character_uid, call.id
            )
            assert result == identity.run_id
        assert len(requests) == 1
    finally:
        await client.aclose()


@pytest.mark.parametrize("invalid", [None, "member_id", "character_id", "character_uid", "stage_uid", "version"])
async def test_pinned_call_admission_has_no_remote_read(db_session_factory, monkeypatch, invalid):
    from types import SimpleNamespace
    from app.models import CallFinalizationIntent, Character

    _, identity, call, _ = await admitted(db_session_factory)
    async with db_session_factory() as db:
        character_uid = (await db.get(Character, identity.character_id)).character_uid
        intent = await db.get(CallFinalizationIntent, call.id)
        request = {"version": 1, "member_id": identity.member_id,
                   "character_id": identity.character_id, "character_uid": str(character_uid),
                   "stage_uid": str(identity.stage_uid), "body": {}}
        if invalid:
            request[invalid] = 2 if invalid == "version" else "wrong"
        intent.session_request = request
        intent.session_idempotency_key = "pinned-session-key"
        intent.session_requested_at = NOW
        await db.commit()
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", db_session_factory)
    monkeypatch.setattr(chat_svc, "get_settings", lambda: SimpleNamespace(chat_bound_run_admission_enabled=True))
    remote = AsyncMock(side_effect=AssertionError("pinned admission performed remote read"))
    monkeypatch.setattr(chat_svc, "_is_usable", remote)
    if invalid:
        with pytest.raises(ValueError, match="RUN_IDENTITY_CONFLICT"):
            await chat_svc.ensure_run_for_call(make_chat(), identity.member_id, identity.character_id, character_uid, call.id)
    else:
        assert await chat_svc.ensure_run_for_call(make_chat(), identity.member_id, identity.character_id, character_uid, call.id) == identity.run_id
    remote.assert_not_awaited()


async def test_legacy_pin_uses_scalar_control_under_new_flag(db_session_factory, monkeypatch):
    chat = make_chat()
    from types import SimpleNamespace
    from app.models import Character
    from app.services.character import chat_svc_control

    _, identity, call, _ = await admitted(db_session_factory)
    async with db_session_factory() as db:
        uid = (await db.get(Character, identity.character_id)).character_uid
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", db_session_factory)
    monkeypatch.setattr(chat_svc, "get_settings", lambda: SimpleNamespace(chat_bound_run_admission_enabled=True))
    full = AsyncMock(side_effect=AssertionError("full run read"))
    scalar = AsyncMock(return_value=SimpleNamespace(admits_generation=True))
    monkeypatch.setattr(chat_svc, "_is_usable", full)
    monkeypatch.setattr(chat_svc_control, "read_control", scalar)
    assert await chat_svc.ensure_run_for_call(chat, identity.member_id, identity.character_id, uid, call.id) == identity.run_id
    scalar.assert_awaited_once_with(chat, identity.member_id, identity.run_id, character_uid=uid, chapter_uid=identity.stage_uid)
    full.assert_not_awaited()


@pytest.mark.parametrize("code,expected", [("RUN_NOT_FOUND", 1), ("CHAPTER_NOT_ACTIVE", 1), ("GENERATION_IN_PROGRESS", 0)])
async def test_authoritative_rejection_schedules_one_recovery(monkeypatch, code, expected):
    chat = make_chat()
    from types import SimpleNamespace
    monkeypatch.setattr(routes, "get_settings", lambda: SimpleNamespace(chat_bound_run_admission_enabled=True))
    monkeypatch.setattr(routes, "normalize_upstream_error", AsyncMock(return_value=SimpleNamespace(code=code)))
    monkeypatch.setattr(routes, "public_error_response", lambda error, **kwargs: error.code)
    repair = AsyncMock()
    monkeypatch.setattr(chat_svc, "enqueue_run", repair)
    fence = AsyncMock()
    monkeypatch.setattr(routes, "_fence_unaccepted", fence)
    lease = SimpleNamespace(aclose=AsyncMock())
    binding = SimpleNamespace(run_id="run", turn_id="turn")
    result = await routes._relay_post_stream(
        chat,
        None, managed=SimpleNamespace(response=SimpleNamespace(status_code=409)),
        lease=lease, binding=binding,
        context=SimpleNamespace(character_id=2), member_id=1,
    )
    assert result == code and repair.await_count == expected
    lease.aclose.assert_awaited_once()
    # A rejected POST never reached `accepted`; its attempt is settled by fence.
    fence.assert_awaited_once_with(chat, binding, None)


@pytest.mark.parametrize("fence", ["end_requested_at", "completed_at", "run_closed"])
async def test_local_admission_keeps_completion_fences(db_session_factory, monkeypatch, fence):
    from types import SimpleNamespace
    from app.models import CallFinalizationIntent, Character
    _, identity, call, _ = await admitted(db_session_factory)
    async with db_session_factory() as db:
        uid = (await db.get(Character, identity.character_id)).character_uid
        if fence == "run_closed":
            (await db.get(ChatRunFinalization, identity.run_id)).close_without_settlement = True
        else:
            setattr(await db.get(CallFinalizationIntent, call.id), fence, NOW)
        await db.commit()
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", db_session_factory)
    monkeypatch.setattr(chat_svc, "get_settings", lambda: SimpleNamespace(chat_bound_run_admission_enabled=True))
    with pytest.raises(DomainError) as exc:
        await chat_svc.ensure_run_for_call(make_chat(), identity.member_id, identity.character_id, uid, call.id)
    assert exc.value.status_code == 409
