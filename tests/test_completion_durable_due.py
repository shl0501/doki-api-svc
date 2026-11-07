from datetime import timedelta

import pytest

from app.models import ChatRunFinalization
from app.services.conversation import finalization as f
from app.services.conversation import finalization_lifecycle as lifecycle
from tests.test_call_lifecycle_commands import NOW, prepared, completion_for
from tests.chat_clients import make_chat


async def test_remote_one_second_redelivery_cannot_reclaim_five_second_local_due(db):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    claim, _ = await lifecycle.claim_completion(db, event=event, now=NOW + timedelta(seconds=3), lease_seconds=90)
    await f.record_retry(db, claim=claim, error_code="GENERATION_PENDING",
        now=NOW + timedelta(seconds=3), next_due=NOW + timedelta(seconds=8))
    await db.commit()
    row = await db.get(ChatRunFinalization, identity.run_id)
    attempts = row.attempt_count
    with pytest.raises(RuntimeError, match="completion is not locally due"):
        await lifecycle.claim_completion(db, event=event, now=NOW + timedelta(seconds=4), lease_seconds=90)
    assert row.state == "pending" and row.lease_token is None
    assert row.attempt_count == attempts
    ready, applied = await lifecycle.claim_completion(db, event=event, now=NOW + timedelta(seconds=8), lease_seconds=90)
    assert ready is not None and not applied
    assert row.attempt_count == attempts + 1


async def test_past_remote_due_still_waits_the_local_backoff(db):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    claim, _ = await lifecycle.claim_completion(db, event=event, now=NOW, lease_seconds=90)
    # 원격 due 가 이미 지나 있으면 옛 코드는 available_at 을 NOW 로 당겼다(즉시 재클레임).
    await f.record_retry(db, claim=claim, error_code="GENERATION_PENDING",
        now=NOW, next_due=NOW - timedelta(seconds=5))
    await db.commit()
    row = await db.get(ChatRunFinalization, identity.run_id)
    # SQLite 대역은 tzinfo 를 떨어뜨리므로 저장된 값을 UTC 로 되돌려 비교한다.
    assert f._utc(row.available_at) == NOW + timedelta(seconds=1)
    with pytest.raises(RuntimeError, match="completion is not locally due"):
        await lifecycle.claim_completion(db, event=event, now=NOW + timedelta(seconds=0.5), lease_seconds=90)
    ready, applied = await lifecycle.claim_completion(db, event=event, now=NOW + timedelta(seconds=1), lease_seconds=90)
    assert ready is not None and not applied


async def test_not_due_keeps_received_claim_without_reconcile_release_or_ack(db_session_factory, monkeypatch):
    from app.services.conversation import finalization_worker as worker
    from app.services.character import chat_svc_lifecycle as transport
    from app.services.conversation import completion_diagnostics as diagnostics

    async with db_session_factory() as db:
        identity, _, _, body = await prepared(db)
        event = await completion_for(db, identity, body)
        claim, _ = await lifecycle.claim_completion(db, event=event, now=NOW + timedelta(seconds=3), lease_seconds=90)
        await f.record_retry(db, claim=claim, error_code="GENERATION_PENDING", now=NOW + timedelta(seconds=3),
            next_due=NOW + timedelta(seconds=8))
        await db.commit()
        before_attempts = (await db.get(ChatRunFinalization, identity.run_id)).attempt_count
    monkeypatch.setattr(worker, "now", lambda: NOW + timedelta(seconds=4))
    released = []
    async def release(chat, references):
        released.extend(references)
        return (event.operationId,)
    async def forbidden(*args, **kwargs):
        raise AssertionError("not-due completion cannot reconcile or ACK")
    monkeypatch.setattr(transport, "release_references", release)
    monkeypatch.setattr(transport, "acknowledge_references", forbidden)
    monkeypatch.setattr(worker, "_completed_turns_available", forbidden)
    before = diagnostics.snapshot()["local_due_future"]
    attempt = lifecycle._CompletionAttempt()
    assert not await lifecycle._process_completion(make_chat(), db_session_factory, event, attempt=attempt)
    assert released == []
    assert attempt.reason == "local_due_future" and attempt.outcome == "deferred"
    assert diagnostics.snapshot()["local_due_future"] == before + 1
    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.attempt_count == before_attempts and row.lease_token is None
        assert row.lifecycle_applied_at is None and row.lifecycle_ack_pending_token is None
        assert row.lifecycle_completion_payload['resultDigest'] == event.resultDigest


async def test_wrong_identity_is_rejected_before_due_disposition(db):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    row = await db.get(ChatRunFinalization, identity.run_id)
    row.state, row.last_error_code = "pending", "GENERATION_PENDING"
    row.available_at = NOW + timedelta(seconds=50)
    foreign = event.model_copy(update={"userId": "999999"})
    assert await lifecycle.claim_completion(db, event=foreign, now=NOW + timedelta(seconds=4), lease_seconds=90) == (None, False)


def test_diagnostic_counters_are_fixed_and_saturate(monkeypatch):
    from app.services.conversation import completion_diagnostics as diagnostics

    monkeypatch.setitem(diagnostics._counts, "cursor_gap", 1_000_000)
    diagnostics.record_pending("cursor_gap")
    diagnostics.record_pending("private-user-payload")
    assert diagnostics.snapshot()["cursor_gap"] == 1_000_000
    assert set(diagnostics.snapshot()) == diagnostics.REASONS
    trace, token = diagnostics.start_trace()
    try:
        diagnostics.record_readiness("control_missing")
        assert trace.reason == "control_missing"
        with pytest.raises(ValueError):
            diagnostics.record_readiness("private-user-payload")
    finally:
        diagnostics.finish_trace(token)
    diagnostics.record_readiness("cursor_gap")
    assert trace.reason == "control_missing"


@pytest.mark.parametrize("cause", ["control_missing", "control_nonterminal", "admission_open", "cursor_gap", "unfinished_reference"])
async def test_readiness_diagnostics_classify_existing_fences(db, monkeypatch, cause):
    from sqlalchemy import select
    from app.config import get_settings
    from app.models import ChatRunControlProjection, ChatStreamTurn, ChattingRoom
    from app.services.conversation import completion_diagnostics as diagnostics

    monkeypatch.setattr(get_settings(), "chat_run_events_enabled", True)
    identity, call, _, _ = await prepared(db)
    if cause != "control_missing":
        db.add(ChatRunControlProjection(run_id=identity.run_id, state_version=1,
            state_digest="a" * 64, admission_closed=cause != "admission_open",
            status="ACTIVE" if cause == "control_nonterminal" else "COMPLETED",
            used_turns=1 if cause == "cursor_gap" else 0, assessed_through_turn=0,
            cutoff_turn=None, content_ref="synthetic", applied_through_turn=0))
    if cause == "unfinished_reference":
        room = await db.scalar(select(ChattingRoom))
        db.add(ChatStreamTurn(member_id=identity.member_id, character_id=identity.character_id,
            chatting_room_id=room.id, video_chatting_id=call.id, chat_svc_run_id=identity.run_id,
            client_message_id="pending", user_message="", status="pending"))
    await db.flush()
    trace, token = diagnostics.start_trace()
    try:
        assert await f._unfinished_reference_due(db, identity.run_id) is not None
        assert trace.reason == cause
    finally:
        diagnostics.finish_trace(token)
