"""Single-transaction admission for already bound calls, and every fallback."""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, null, select

from app.api.schemas.chat_stream import ChatStreamRequest
from app.config import get_settings
from app.models import CallFinalizationIntent, ChatRunFinalization
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.services.chat_stream.admission import admit_bound_message
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.types import StreamOperationKind
from tests.services.test_call_finalization import seed

pytestmark = pytest.mark.asyncio


def body(client_message_id="client-1", message="안녕"):
    return ChatStreamRequest(client_message_id=client_message_id, message=message)


async def bound_call(db, monkeypatch, *, enabled=True, session_request=True, baseline=True):
    """An active call whose intent already pinned a run, as the fast path needs."""
    from app.models import Character

    monkeypatch.setattr(
        get_settings(), "chat_bound_run_admission_enabled", enabled, raising=False
    )
    _, identity, call = await seed(db)
    character = await db.get(Character, identity.character_id)
    character.chat_enabled = True
    run = await db.get(ChatRunFinalization, identity.run_id)
    if not baseline:
        run.affinity_base = None
    intent = await db.get(CallFinalizationIntent, call.id)
    if session_request:
        intent.session_request = {
            "version": 1,
            "member_id": identity.member_id,
            "character_id": identity.character_id,
            "character_uid": str(character.character_uid),
            "stage_uid": str(identity.stage_uid),
            "body": {},
        }
        intent.session_idempotency_key = uuid4().hex
        intent.session_requested_at = datetime.now(timezone.utc)
    await db.flush()
    return identity, call, character


async def turn_count(db):
    return await db.scalar(select(func.count()).select_from(ChatStreamTurn))


async def test_the_route_helper_spends_exactly_one_admission_session(
    db_session_factory, monkeypatch
):
    from app.api.routes import conversation_stream as routes
    from app.services.common import admission_phases

    async with db_session_factory() as db:
        identity, _, character = await bound_call(db, monkeypatch)
        handle = character.handle
        await db.commit()
    monkeypatch.setattr(routes, "AsyncSessionLocal", db_session_factory)
    admission_phases.reset()
    admission_phases.install(db_session_factory.kw["bind"])
    try:
        admission_phases.bind("request-1")
        admission = await routes._bound_admission(
            member_id=identity.member_id, character_ref=handle, body=body()
        )
        records = admission_phases.snapshot()["records"]
    finally:
        admission_phases.reset()

    assert admission is not None and admission.binding.created is True
    sessions = [row for row in records if row["event"] == "admission_db_session"]
    assert [row["phase"] for row in sessions] == ["bound_admission"]
    assert sessions[0]["commits"] == 1 and sessions[0]["rollbacks"] == 0
    assert sessions[0]["released_ns"] is not None
    phases = [
        row["phase"] for row in records if row["event"] == "admission_phase"
    ]
    assert phases == ["admission_tx"]


async def test_bound_call_creates_and_binds_the_turn_before_any_commit(db, monkeypatch):
    identity, call, character = await bound_call(db, monkeypatch)

    admission = await admit_bound_message(
        db, member_id=identity.member_id, character_ref=character.handle, body=body()
    )

    assert admission is not None
    binding = admission.binding
    assert binding.created is True and binding.run_id == identity.run_id
    assert binding.video_chatting_id == call.id
    assert binding.status == "pending" and binding.generation_attempt == 0
    assert admission.context.character_id == identity.character_id
    assert admission.context.video_chatting_id == call.id
    # The service never commits; the route owns the single commit.
    assert db.in_transaction()
    assert await turn_count(db) == 1


async def test_the_service_never_opens_a_session_or_calls_chat(db, monkeypatch):
    identity, _, character = await bound_call(db, monkeypatch)

    def forbidden(*args, **kwargs):
        raise AssertionError("the bound path must not open another session")

    async def no_remote(*args, **kwargs):
        raise AssertionError("the bound path must not call chat-svc")

    monkeypatch.setattr("app.db.session.AsyncSessionLocal", forbidden)
    monkeypatch.setattr("app.services.character.chat_svc.ensure_run_for_call", no_remote)
    monkeypatch.setattr("app.services.character.chat_svc.resolve_run_identity", no_remote)

    assert await admit_bound_message(
        db, member_id=identity.member_id, character_ref=character.handle, body=body()
    ) is not None


@pytest.mark.parametrize(
    "reason",
    [
        "flag off",
        "call without a pinned run",
        "legacy binding",
        "session request version",
        "session request stage",
        "session request member",
        "unrequested session",
    ],
)
async def test_declines_without_writing_a_turn(db, monkeypatch, reason):
    identity, call, character = await bound_call(
        db, monkeypatch, enabled=reason != "flag off"
    )
    intent = await db.get(CallFinalizationIntent, call.id)
    overrides = {
        "session request version": {"version": 2},
        "session request stage": {"stage_uid": str(uuid4())},
        "session request member": {"member_id": 999},
    }
    if reason == "call without a pinned run":
        intent.run_id = None
    elif reason == "legacy binding":
        # The JSON column stores Python None as JSON null, which the paired
        # CHECK constraint rejects; the legacy row holds a real SQL NULL.
        intent.session_request = null()
        intent.session_idempotency_key = None
        intent.session_requested_at = None
    elif reason == "unrequested session":
        intent.session_requested_at = None
    elif reason in overrides:
        # Reassign so SQLAlchemy sees the JSON column change.
        intent.session_request = {**intent.session_request, **overrides[reason]}
    await db.flush()

    admission = await admit_bound_message(
        db, member_id=identity.member_id, character_ref=character.handle, body=body()
    )

    assert admission is None, reason
    assert await turn_count(db) == 0


async def test_legacy_run_without_a_baseline_declines(db, monkeypatch):
    identity, _, character = await bound_call(db, monkeypatch, baseline=False)

    assert await admit_bound_message(
        db, member_id=identity.member_id, character_ref=character.handle, body=body()
    ) is None
    assert await turn_count(db) == 0


async def test_a_message_without_an_active_call_declines(db, monkeypatch):
    from app.models import VideoChatting

    identity, call, character = await bound_call(db, monkeypatch)
    (await db.get(VideoChatting, call.id)).status = "ended"
    await db.flush()

    assert await admit_bound_message(
        db, member_id=identity.member_id, character_ref=character.handle, body=body()
    ) is None
    assert await turn_count(db) == 0


async def test_reused_client_message_id_declines_and_leaves_the_turn_untouched(
    db, monkeypatch
):
    identity, call, character = await bound_call(db, monkeypatch)
    admission = await admit_bound_message(
        db, member_id=identity.member_id, character_ref=character.handle, body=body()
    )
    assert admission is not None
    await db.commit()
    before = await db.get(ChatStreamTurn, admission.binding.turn_id)
    generation_attempt = before.generation_attempt

    again = await admit_bound_message(
        db, member_id=identity.member_id, character_ref=character.handle, body=body()
    )

    assert again is None
    assert await turn_count(db) == 1
    after = await db.get(ChatStreamTurn, admission.binding.turn_id)
    assert after.generation_attempt == generation_attempt
    assert after.status == "pending"


async def test_same_client_id_with_a_different_body_declines_without_writing(
    db, monkeypatch
):
    identity, _, character = await bound_call(db, monkeypatch)
    first = await admit_bound_message(
        db, member_id=identity.member_id, character_ref=character.handle, body=body()
    )
    assert first is not None
    await db.commit()

    assert await admit_bound_message(
        db,
        member_id=identity.member_id,
        character_ref=character.handle,
        body=body(message="다른 본문"),
    ) is None
    assert await turn_count(db) == 1


async def test_an_opening_turn_with_the_same_id_declines(db, monkeypatch):
    identity, call, character = await bound_call(db, monkeypatch)
    from app.services.chat_stream.context import get_or_create_stream_room

    room = await get_or_create_stream_room(
        db, member_id=identity.member_id, character_id=identity.character_id
    )
    await ChatStreamLedger.admit(
        db,
        member_id=identity.member_id,
        character_id=identity.character_id,
        chatting_room_id=room.id,
        client_message_id="client-1",
        user_message="",
        operation_kind=StreamOperationKind.OPENING,
        video_chatting_id=call.id,
    )
    await db.flush()

    assert await admit_bound_message(
        db, member_id=identity.member_id, character_ref=character.handle, body=body()
    ) is None
    assert await turn_count(db) == 1


async def test_an_end_request_rejects_with_the_existing_call_code(db, monkeypatch):
    identity, call, character = await bound_call(db, monkeypatch)
    intent = await db.get(CallFinalizationIntent, call.id)
    intent.end_requested_at = datetime.now(timezone.utc)
    await db.flush()

    with pytest.raises(HTTPException) as error:
        await admit_bound_message(
            db, member_id=identity.member_id, character_ref=character.handle, body=body()
        )

    assert error.value.status_code == 409
    assert error.value.detail["code"] == "CALL_FINALIZATION_IN_PROGRESS"
    assert await turn_count(db) == 0


async def test_a_closed_run_blocks_generation_instead_of_admitting(db, monkeypatch):
    identity, _, character = await bound_call(db, monkeypatch)
    run = await db.get(ChatRunFinalization, identity.run_id)
    run.close_without_settlement = True
    await db.flush()

    with pytest.raises(HTTPException) as error:
        await admit_bound_message(
            db, member_id=identity.member_id, character_ref=character.handle, body=body()
        )

    assert error.value.status_code in (409, 410)
    assert await turn_count(db) == 0
