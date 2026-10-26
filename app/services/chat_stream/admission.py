"""Admit an already bound call message in one transaction.

The fast path only accepts the case that needs no remote lookup: an active call
whose finalization intent already pinned a run, a registered run identity, a
validated session request, and a client message id that has never been used. It
resolves the context, fences the call and run, creates the turn and binds the run
under the same pair lock, and leaves the single commit to the caller.

Anything else returns None before writing a turn or touching retry state, so the
caller can roll back a read-only transaction and run the original flow unchanged.
The route imports this service; this service never imports the route.
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas.chat_stream import ChatStreamRequest
from app.config import get_settings
from app.services.chat_stream.context import (
    StreamContext,
    get_or_create_stream_room,
    resolve_stream_character,
)
from app.services.chat_stream.ledger import ChatStreamLedger, ClientMessageIdReused
from app.services.chat_stream.types import GenerationExecutionMode, StreamOperationKind


@dataclass(frozen=True, slots=True)
class MessageBinding:
    turn_id: str
    member_id: int
    character_id: int
    user_message: str
    client_message_id: str
    operation_kind: StreamOperationKind
    run_id: str | None
    video_chatting_id: int | None
    generation_job_id: str | None
    generation_attempt: int
    execution_mode: GenerationExecutionMode | None
    last_event_id: int
    terminal_event_id: int | None
    failure_retryable: bool | None
    status: str
    created: bool
    committed_turn_no: int | None = None


@dataclass(frozen=True, slots=True)
class BoundAdmission:
    """binding.created is always True and binding.run_id is never None.

    The context travels with the binding because the relay and the enqueue path
    still need the resolved character; recomputing it would reopen the session
    this path exists to remove.
    """

    binding: MessageBinding
    context: StreamContext


def message_binding(turn, *, created: bool) -> MessageBinding:
    mode = (
        GenerationExecutionMode(turn.execution_mode)
        if turn.execution_mode is not None
        else None
    )
    return MessageBinding(
        turn_id=turn.id,
        member_id=turn.member_id,
        character_id=turn.character_id,
        user_message=turn.user_message,
        client_message_id=turn.client_message_id,
        operation_kind=StreamOperationKind(turn.operation_kind),
        run_id=turn.chat_svc_run_id,
        video_chatting_id=turn.video_chatting_id,
        generation_job_id=turn.generation_job_id,
        generation_attempt=turn.generation_attempt,
        execution_mode=mode,
        last_event_id=turn.last_event_id,
        terminal_event_id=turn.terminal_event_id,
        failure_retryable=turn.failure_retryable,
        committed_turn_no=turn.committed_turn_no,
        status=str(turn.status),
        created=created,
    )


def _session_request_matches(intent, *, member_id, character_id, character_uid, stage_uid) -> bool:
    """Same fixed session request check the bound-run path already enforces.

    A legacy or mismatched binding is not rejected here: the original flow owns
    that decision and its error, so this path only declines to take the shortcut.
    """
    request = intent.session_request
    return (
        isinstance(request, dict)
        and type(request.get("version")) is int
        and request.get("version") == 1
        and type(request.get("member_id")) is int
        and request.get("member_id") == member_id
        and type(request.get("character_id")) is int
        and request.get("character_id") == character_id
        and request.get("character_uid") == str(character_uid)
        and request.get("stage_uid") == str(stage_uid)
        and bool(intent.session_idempotency_key)
        and intent.session_requested_at is not None
    )


async def admit_bound_message(
    db: AsyncSession, *, member_id: int, character_ref: str, body: ChatStreamRequest,
    dispatch_claim=None,
) -> BoundAdmission | None:
    from app.models import CallFinalizationIntent
    from app.services.conversation import finalization

    if not get_settings().chat_bound_run_admission_enabled:
        return None
    character = await resolve_stream_character(
        db, character_ref=character_ref, member_id=member_id
    )
    # The pair lock orders this admission against end, binding and recovery
    # exactly as the original flow does, and every check below runs under it.
    await finalization.lock_pair(db, member_id, character.id)
    room = await get_or_create_stream_room(
        db, member_id=member_id, character_id=character.id
    )
    await db.flush()
    call_id = await finalization.capture_admitted_call(
        db, member_id=member_id, character_id=character.id
    )
    if call_id is None:
        return None  # Plain stream messages still open their own run.
    intent = await db.get(CallFinalizationIntent, call_id)
    run_id = intent.run_id if intent is not None else None
    if not run_id:
        return None  # The call has no pinned run yet; binding wait owns that.
    identity = await finalization.registered_run_identity(
        db, member_id=member_id, character_id=character.id, run_id=run_id
    )
    if identity is None:
        return None  # Only a registered run can use the bound admission shortcut.
    if not _session_request_matches(
        intent,
        member_id=member_id,
        character_id=character.id,
        character_uid=character.character_uid,
        stage_uid=identity.stage_uid,
    ):
        return None
    context = StreamContext(
        character_id=character.id,
        character_uid=character.character_uid,
        character_handle=character.handle,
        chatting_room_id=room.id,
        video_chatting_id=call_id,
    )
    try:
        existing = await ChatStreamLedger.lookup(
            db,
            member_id=member_id,
            character_id=character.id,
            chatting_room_id=room.id,
            client_message_id=body.client_message_id,
            user_message=body.message,
            operation_kind=StreamOperationKind.MESSAGE,
        )
    except ClientMessageIdReused:
        # Reuse with a different body is the original flow's 409, not this
        # path's error. Nothing was written, so falling back changes nothing.
        return None
    if existing is not None:
        return None  # Retry and replay keep their attempt pinning rules.
    result = await ChatStreamLedger.admit(
        db,
        member_id=member_id,
        character_id=character.id,
        chatting_room_id=room.id,
        client_message_id=body.client_message_id,
        user_message=body.message,
        operation_kind=StreamOperationKind.MESSAGE,
        video_chatting_id=call_id,
    )
    if not result.created:
        # A concurrent admission won the insert; its owner keeps the turn.
        return None
    turn = await finalization.bind_admitted_run(
        db, turn_id=result.turn.id, identity=identity, dispatch_claim=dispatch_claim
    )
    return BoundAdmission(binding=message_binding(turn, created=True), context=context)
