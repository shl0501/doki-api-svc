"""Durable command delivery and completion application, independent of HTTP waiters."""

import asyncio
import copy
import gc
import hashlib
import json
import weakref
from contextlib import contextmanager
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import event, func, select

from app.models import (
    ChatRunFinalization,
    ChatStreamTurn,
    ChattingHistory,
    ChattingRoom,
    MemberStageSettlement,
)
from app.models.character.character import Character
from app.services.conversation import finalization as f
from app.services.conversation import finalization_lifecycle as lifecycle
from app.services.character.chat_svc_lifecycle import Completion
from tests.services.test_call_finalization import NOW, seed
from tests.chat_clients import make_chat

pytestmark = [pytest.mark.asyncio, pytest.mark.independent_transactions]


@contextmanager
def count_commits(db_session_factory):
    engine = db_session_factory.kw["bind"].sync_engine
    commits = []

    def committed(conn):
        commits.append(1)

    event.listen(engine, "commit", committed)
    try:
        yield commits
    finally:
        event.remove(engine, "commit", committed)


def digest(result):
    return hashlib.sha256(
        json.dumps(
            result, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


async def prepared(db):
    _, identity, call = await seed(db)
    await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=NOW)
    claim = await f.claim_due(db, now=NOW + timedelta(seconds=1), lease_seconds=90)
    body = await lifecycle.prepare_command(
        db, claim=claim, command_kind="FINALIZE", now=NOW + timedelta(seconds=2)
    )
    await db.commit()
    return identity, call, claim, body


async def completion_for(db, identity, body):
    character_uid = await db.scalar(
        select(Character.character_uid).where(Character.id == identity.character_id)
    )
    result = {
        "kind": "SETTLED",
        "status": "COMPLETED",
        "turnLimit": 10,
        "cutoffTurn": 1,
        "assessedThroughTurn": 1,
        "settlement": {
            "outcome": "PASS",
            "reasonCodes": ["GOOD"],
            "affinityScore": 42,
            "affinityTarget": 60,
        },
        "axes": {"familiarity": 14},
    }
    return Completion.model_validate(
        {
            "operationId": body["operationId"],
            "claimToken": str(uuid4()),
            "resultVersion": 1,
            "resultDigest": digest(result),
            "userId": str(identity.member_id),
            "runId": identity.run_id,
            "characterUid": str(character_uid),
            "chapterUid": str(identity.stage_uid),
            "commandKind": "FINALIZE",
            "result": result,
        }
    )


async def prepared_abandoned_close(db):
    _, identity, call = await seed(db)
    await f.request_run(db, run_id=identity.run_id, force=False, turn_no=1)
    claim = await f.claim_due(db, now=NOW + timedelta(seconds=1), lease_seconds=90)
    body = await lifecycle.prepare_command(
        db,
        claim=claim,
        command_kind="CLOSE_WITHOUT_SETTLEMENT",
        now=NOW + timedelta(seconds=2),
    )
    assert await lifecycle.mark_dispatched(
        db,
        claim=claim,
        operation_id=body["operationId"],
        now=NOW + timedelta(seconds=3),
    )
    await db.commit()
    result = {
        "kind": "CLOSED",
        "status": "ABANDONED",
        "turnLimit": 10,
        "cutoffTurn": 1,
        "assessedThroughTurn": 1,
        "settlement": None,
        "axes": None,
    }
    character_uid = await db.scalar(
        select(Character.character_uid).where(Character.id == identity.character_id)
    )
    event = Completion.model_validate(
        {
            "operationId": body["operationId"],
            "claimToken": str(uuid4()),
            "resultVersion": 1,
            "resultDigest": digest(result),
            "userId": str(identity.member_id),
            "runId": identity.run_id,
            "characterUid": str(character_uid),
            "chapterUid": str(identity.stage_uid),
            "commandKind": "CLOSE_WITHOUT_SETTLEMENT",
            "result": result,
        }
    )
    return identity, call, event


async def test_command_identity_survives_retry_and_changed_request_does_not_replace_it(
    db,
):
    identity, _, claim, body = await prepared(db)
    again = await lifecycle.prepare_command(
        db,
        claim=claim,
        command_kind="CLOSE_WITHOUT_SETTLEMENT",
        now=NOW + timedelta(seconds=3),
    )
    assert again == body
    row = await db.get(ChatRunFinalization, identity.run_id)
    assert row.lifecycle_request == body
    assert row.lifecycle_dispatched_at is None


async def test_accepted_command_releases_execution_but_never_completes_public_end(db):
    identity, call, claim, body = await prepared(db)
    assert await lifecycle.mark_dispatched(
        db,
        claim=claim,
        operation_id=body["operationId"],
        now=NOW + timedelta(seconds=3),
    )
    state = await f.read_call_state(db, call_id=call.id)
    assert not state.completed and state.settlement is None
    assert (
        await f.claim_due(db, now=NOW + timedelta(seconds=4), lease_seconds=90) is None
    )
    row = await db.get(ChatRunFinalization, identity.run_id)
    assert row.lease_token is None


async def test_lost_acceptance_response_retries_same_immutable_command(db):
    _, _, claim, body = await prepared(db)
    await f.record_retry(
        db,
        claim=claim,
        error_code="LIFECYCLE_SEND_FAILED",
        now=NOW + timedelta(seconds=3),
    )
    retry = await f.claim_due(db, now=NOW + timedelta(seconds=20), lease_seconds=90)
    assert (
        await lifecycle.prepare_command(
            db, claim=retry, command_kind="FINALIZE", now=NOW + timedelta(seconds=21)
        )
        == body
    )


async def test_completion_and_business_dedup_commit_together_and_replay_once(db):
    identity, call, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    claim, already = await lifecycle.claim_completion(
        db, event=event, now=NOW + timedelta(seconds=3), lease_seconds=90
    )
    assert claim is not None and not already
    assert (
        await lifecycle.apply_completion(
            db, claim=claim, event=event, now=NOW + timedelta(seconds=4)
        )
        == "succeeded"
    )
    await db.commit()
    again, already = await lifecycle.claim_completion(
        db, event=event, now=NOW + timedelta(seconds=5), lease_seconds=90
    )
    assert again is None and already
    assert (await f.read_call_state(db, call_id=call.id)).completed
    assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == 1
    assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 1
    row = await db.get(ChatRunFinalization, identity.run_id)
    assert row.lifecycle_result_digest == event.resultDigest
    assert row.lifecycle_request is None  # no retained completed request payload


async def test_settled_completion_records_affinity_like_the_finalize_path(db):
    """완료 결과로 정산해도 `/finalize` 경로와 같이 점수를 덮어쓰고 목표를 offset 에 더한다."""
    from app.models import MemberCharacter

    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    claim, _ = await lifecycle.claim_completion(
        db, event=event, now=NOW + timedelta(seconds=3), lease_seconds=90
    )
    assert await lifecycle.apply_completion(
        db, claim=claim, event=event, now=NOW + timedelta(seconds=4)
    ) == "succeeded"
    pair = await db.scalar(select(MemberCharacter))
    assert pair.cleared_stage_count == 1
    assert pair.affinity_score == 42 and pair.affinity_offset == 60
    assert pair.affinity_run_id == identity.run_id
    row = await db.get(ChatRunFinalization, identity.run_id)
    assert row.settlement["affinity_score"] == 42
    assert row.settlement["affinity_target"] == 60


@pytest.mark.parametrize(
    "settlement",
    [
        {"outcome": "PASS", "reasonCodes": ["GOOD"]},
        {"outcome": "PASS", "reasonCodes": ["GOOD"], "affinityScore": -1, "affinityTarget": 60},
        {"outcome": "PASS", "reasonCodes": ["GOOD"], "affinityScore": True, "affinityTarget": 60},
    ],
)
async def test_settled_completion_without_a_writable_affinity_is_rejected(db, settlement):
    identity, _, _, body = await prepared(db)
    data = (await completion_for(db, identity, body)).model_dump(mode="json")
    data["result"]["settlement"] = settlement
    data["resultDigest"] = digest(data["result"])
    with pytest.raises(ValueError):
        Completion.model_validate(data)


async def test_rolled_back_completion_remains_replayable(db):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    claim, _ = await lifecycle.claim_completion(
        db, event=event, now=NOW + timedelta(seconds=3), lease_seconds=90
    )
    await db.commit()
    await lifecycle.apply_completion(
        db, claim=claim, event=event, now=NOW + timedelta(seconds=4)
    )
    await db.rollback()
    assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == 0
    claim2, already = await lifecycle.claim_completion(
        db, event=event, now=NOW + timedelta(seconds=95), lease_seconds=90
    )
    assert claim2 is not None and not already


@pytest.mark.parametrize(
    "field,value",
    [
        ("userId", "999"),
        ("runId", "wrong-run"),
        ("operationId", "wrong-operation"),
        ("chapterUid", str(uuid4())),
        ("characterUid", str(uuid4())),
    ],
    # 값에 임의 uuid 가 들어가므로 id 는 필드 이름으로 고정한다 — 워커마다 수집 결과가 같아야
    # pytest-xdist 가 돈다.
    ids=["userId", "runId", "operationId", "chapterUid", "characterUid"],
)
async def test_foreign_stale_completion_cannot_take_ownership_or_apply(
    db, field, value
):
    identity, _, original_claim, body = await prepared(db)
    event = await completion_for(db, identity, body)
    event = event.model_copy(update={field: value})
    assert await lifecycle.claim_completion(
        db, event=event, now=NOW + timedelta(seconds=3), lease_seconds=90
    ) == (None, False)
    row = await db.get(ChatRunFinalization, identity.run_id)
    assert row.lease_token == original_claim.lease_token
    assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == 0


async def test_malformed_result_digest_or_cursor_gap_is_not_closure_proof(db):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    malformed = copy.deepcopy(event.model_dump(mode="json"))
    malformed["result"]["assessedThroughTurn"] = 0
    malformed["resultDigest"] = digest(malformed["result"])
    with pytest.raises(ValueError):
        Completion.model_validate(malformed)
    malformed = event.model_dump(mode="json")
    malformed["resultDigest"] = "0" * 64
    with pytest.raises(ValueError):
        Completion.model_validate(malformed)


async def test_lost_ack_response_leaves_durable_retry_after_effects_commit(db):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    claim, _ = await lifecycle.claim_completion(
        db, event=event, now=NOW + timedelta(seconds=3), lease_seconds=90
    )
    await lifecycle.apply_completion(
        db, claim=claim, event=event, now=NOW + timedelta(seconds=4)
    )
    await db.commit()
    row = await db.get(ChatRunFinalization, identity.run_id)
    assert row.lifecycle_ack_pending_token == event.claimToken
    assert row.lifecycle_acknowledged_at is None
    assert await lifecycle.pending_acknowledgements(db) == (event.acknowledgement(),)
    await lifecycle.mark_acknowledged(
        db, acknowledgement=event.acknowledgement(), now=NOW + timedelta(seconds=5)
    )
    await db.commit()
    assert not await lifecycle.pending_acknowledgements(db)
    assert row.lifecycle_ack_pending_token is None


async def test_stale_ack_response_does_not_clear_a_new_claim_token(db):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    claim, _ = await lifecycle.claim_completion(
        db, event=event, now=NOW + timedelta(seconds=3), lease_seconds=90
    )
    await lifecycle.apply_completion(
        db, claim=claim, event=event, now=NOW + timedelta(seconds=4)
    )
    newer = event.model_copy(update={"claimToken": uuid4()})
    assert await lifecycle.claim_completion(
        db, event=newer, now=NOW + timedelta(seconds=5), lease_seconds=90
    ) == (None, True)
    await lifecycle.mark_acknowledged(
        db, acknowledgement=event.acknowledgement(), now=NOW + timedelta(seconds=6)
    )
    row = await db.get(ChatRunFinalization, identity.run_id)
    assert row.lifecycle_ack_pending_token == newer.claimToken
    assert row.lifecycle_acknowledged_at is None


async def test_consumer_reclaims_expired_ack_without_reapplying_business_effects(
    db, db_session_factory, monkeypatch
):
    from app.services.character import chat_svc_lifecycle as transport

    identity, _, _, body = await prepared(db)
    original = await completion_for(db, identity, body)
    claim, _ = await lifecycle.claim_completion(
        db, event=original, now=NOW + timedelta(seconds=3), lease_seconds=90
    )
    assert await lifecycle.apply_completion(
        db, claim=claim, event=original, now=NOW + timedelta(seconds=4)
    ) == "succeeded"
    await db.commit()
    settlements = await db.scalar(select(func.count()).select_from(MemberStageSettlement))
    history = await db.scalar(select(func.count()).select_from(ChattingHistory))

    reclaimed = original.model_copy(update={"claimToken": uuid4()})
    claims = 0
    new_ack_sent = False
    acknowledged = asyncio.Event()

    async def claim_completions(chat, *, limit):
        nonlocal claims
        assert limit == 20
        claims += 1
        return (reclaimed,) if claims == 1 else ()

    async def acknowledge_references(chat, references):
        nonlocal new_ack_sent
        assert len(references) == 1
        reference = references[0]
        if reference["claimToken"] == str(original.claimToken):
            return ()  # Chat's original completion lease expired before this ACK.
        assert reference["claimToken"] == str(reclaimed.claimToken)
        new_ack_sent = True
        return (reference["operationId"],)

    original_flush = lifecycle.flush_acknowledgements

    async def flush_acknowledgements(chat, session_factory):
        await original_flush(chat, session_factory)
        if new_ack_sent:
            acknowledged.set()  # The successful ACK is now committed locally too.

    monkeypatch.setattr(transport, "claim_completions", claim_completions)
    monkeypatch.setattr(transport, "acknowledge_references", acknowledge_references)
    monkeypatch.setattr(lifecycle, "flush_acknowledgements", flush_acknowledgements)
    consumer = asyncio.create_task(
        lifecycle.consume_completions(make_chat(), db_session_factory, poll_seconds=0.01)
    )
    ack_consumer = asyncio.create_task(
        lifecycle.consume_completion_acks(make_chat(), db_session_factory, poll_seconds=0.01)
    )
    try:
        # ACK 순서를 검증하며 소요 시간은 계약이 아니다. 느린 CI PostgreSQL 러너에서
        # 두 consumer의 세션 준비가 0.5초를 넘을 수 있어 다른 이벤트 안전망과 같이 5초로 둔다.
        await asyncio.wait_for(acknowledged.wait(), 5)
    finally:
        consumer.cancel()
        ack_consumer.cancel()
        await asyncio.gather(consumer, ack_consumer, return_exceptions=True)

    db.expire_all()
    row = await db.get(ChatRunFinalization, identity.run_id)
    assert row.lifecycle_ack_pending_token is None
    assert row.lifecycle_acknowledged_at is not None
    assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == settlements
    assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == history


async def test_completion_consumer_metrics_measure_success_after_capacity_release(
    db, db_session_factory, monkeypatch
):
    from app.services.character import chat_svc_lifecycle as transport
    from app.services.conversation import finalization_worker as worker

    worker.completion_events.clear()
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    claims = 0
    ack_committed = asyncio.Event()
    ack_sent = False

    async def claim_completions(chat, *, limit):
        nonlocal claims
        assert limit == 20
        claims += 1
        return (event,) if claims == 1 else ()

    async def acknowledge_references(chat, references):
        nonlocal ack_sent
        ack_sent = True
        return tuple(reference["operationId"] for reference in references)

    original_flush = lifecycle.flush_acknowledgements

    async def flush_acknowledgements(chat, session_factory):
        await original_flush(chat, session_factory)
        if ack_sent:
            ack_committed.set()

    monkeypatch.setattr(transport, "claim_completions", claim_completions)
    monkeypatch.setattr(transport, "acknowledge_references", acknowledge_references)
    monkeypatch.setattr(lifecycle, "flush_acknowledgements", flush_acknowledgements)
    consumer = asyncio.create_task(
        lifecycle.consume_completions(make_chat(), db_session_factory, poll_seconds=0.01)
    )
    ack_consumer = asyncio.create_task(
        lifecycle.consume_completion_acks(make_chat(), db_session_factory, poll_seconds=0.01)
    )
    try:
        await asyncio.wait_for(ack_committed.wait(), 5)
    finally:
        consumer.cancel()
        ack_consumer.cancel()
        await asyncio.gather(consumer, ack_consumer, return_exceptions=True)

    metric = worker.completion_events[-1]
    assert metric.purpose == "end" and metric.outcome == "succeeded"
    assert metric.active <= 1 and metric.waiting == 0
    assert metric.acquire_wait_ms >= 0
    assert metric.claim_ms >= 0
    assert metric.execution_ms >= 0
    assert worker.completion_in_flight.active == 0


async def test_completion_consumer_cancellation_releases_capacity_and_records_owner(
    db, db_session_factory, monkeypatch
):
    from app.services.character import chat_svc_lifecycle as transport
    from app.services.conversation import finalization_worker as worker

    worker.completion_events.clear()
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    entered = asyncio.Event()

    async def claim_completions(chat, *, limit):
        assert limit == 20
        return (event,)

    async def blocked_apply(*args, **kwargs):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(transport, "claim_completions", claim_completions)
    monkeypatch.setattr(lifecycle, "apply_completion", blocked_apply)
    consumer = asyncio.create_task(
        lifecycle.consume_completions(make_chat(), db_session_factory, poll_seconds=0.01)
    )
    # 이 상한은 이벤트가 언젠가 기록된다는 안전망이다. 느린 CI PostgreSQL 러너에서
    # 세션 준비만으로 0.5초를 넘을 수 있으며, 아래 단언이 취소·용량 해제를 따로 검증한다.
    await asyncio.wait_for(entered.wait(), 5)
    consumer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await consumer

    metric = worker.completion_events[-1]
    assert metric.purpose == "end" and metric.outcome == "cancelled"
    assert metric.reason == "completion_apply_cancelled"
    assert metric.active == 0 and metric.waiting == 0
    assert worker.completion_in_flight.active == 0


async def test_completion_consumer_apply_error_releases_capacity_and_records_error(
    db, db_session_factory, monkeypatch
):
    from app.services.character import chat_svc_lifecycle as transport
    from app.services.conversation import finalization_worker as worker

    worker.completion_events.clear()
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    claims = 0

    async def claim_completions(chat, *, limit):
        nonlocal claims
        assert limit == 20
        claims += 1
        return (event,) if claims == 1 else ()

    async def failed_apply(*args, **kwargs):
        raise RuntimeError("synthetic completion apply failure")

    monkeypatch.setattr(transport, "claim_completions", claim_completions)
    monkeypatch.setattr(lifecycle, "apply_completion", failed_apply)
    consumer = asyncio.create_task(
        lifecycle.consume_completions(make_chat(), db_session_factory, poll_seconds=0.01)
    )
    try:
        # 기간이 아니라 error metric 기록 순서를 검증하는 테스트다. 2026-09-18 CI에서
        # PostgreSQL 세션 준비가 0.5초를 넘어 실패해, 동일한 순서 테스트와 같이 5초로 맞춘다.
        async with asyncio.timeout(5):
            while not worker.completion_events:
                await asyncio.sleep(0)
    finally:
        consumer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await consumer

    metric = worker.completion_events[-1]
    assert metric.purpose == "end" and metric.outcome == "error"
    assert metric.reason == "completion_apply_error"
    assert metric.active == 0 and metric.waiting == 0
    assert worker.completion_in_flight.active == 0


async def test_generation_pending_keeps_durable_proof_without_remote_release(
    db_session_factory, monkeypatch
):
    from app.services.character import chat_svc_lifecycle as transport
    from app.services.chat_stream.reconcile_schedule import SweepResult
    from app.services.conversation import finalization_worker as worker

    async with db_session_factory() as db:
        identity, _, _, body = await prepared(db)
        event = await completion_for(db, identity, body)

    async def unfinished(*_args, **_kwargs):
        return SweepResult(True, NOW + timedelta(seconds=30))

    release_started = False

    async def lost_release(chat, references):
        nonlocal release_started
        assert references == (event.acknowledgement(),)
        async with db_session_factory() as fresh:
            row = await fresh.get(ChatRunFinalization, identity.run_id)
            assert row.state == "pending"
            assert row.last_error_code == "GENERATION_PENDING"
            assert row.lease_token is None
            assert row.lifecycle_result_digest is None
            assert row.lifecycle_ack_pending_token is None
        release_started = True
        raise transport.LifecycleTransportError("lost response")

    monkeypatch.setattr(worker, "_completed_turns_available", unfinished)
    monkeypatch.setattr(transport, "release_references", lost_release)
    assert not await lifecycle._process_completion(make_chat(), db_session_factory, event)
    assert not release_started

    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.state == "pending"
        assert row.last_error_code == "GENERATION_PENDING"
        assert row.lifecycle_result_digest is None
        assert row.lifecycle_ack_pending_token is None
        assert await db.scalar(
            select(func.count()).select_from(MemberStageSettlement)
        ) == 0
        assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 0


async def test_distinct_completion_consumers_share_fixed_budget_and_release_all_capacity(
    db_session_factory, monkeypatch
):
    from app.config import get_settings
    from app.services.character import chat_svc_lifecycle as transport
    from app.services.conversation import finalization_worker as worker

    async with db_session_factory() as db:
        identity, _, _, body = await prepared(db)
        original = await completion_for(db, identity, body)

    monkeypatch.setattr(get_settings(), "call_finalization_concurrency", 4)
    remaining = [
        original.model_copy(update={"operationId": f"unknown-{index}"})
        for index in range(4)
    ]
    entered = asyncio.Queue()
    release = asyncio.Event()
    active = maximum = 0
    delivered = []

    async def claim_completions(chat, *, limit):
        assert limit == 20
        if not remaining:
            return ()
        event = remaining.pop()
        delivered.append(event)
        return (event,)

    async def claim_due(db, *, now, lease_seconds, limit):
        # Unknown operation ids are never locally claimable, so the fixed budget
        # is exercised through the delivered batch instead.
        return tuple(
            lifecycle.ClaimedCompletion(claim=None, event=delivered.pop())
            for _ in range(min(limit, len(delivered)))
        )

    async def process_completion(chat, _factory, event, *, attempt, received=False, claim=None):
        nonlocal active, maximum
        attempt.purpose = "end"
        active += 1
        maximum = max(maximum, active)
        await entered.put(event.operationId)
        try:
            await release.wait()
            return lifecycle.CompletionProgress.NO_WORK
        finally:
            active -= 1

    async def no_ack(chat, _references):
        pytest.fail("unknown completions must not be acknowledged")

    monkeypatch.setattr(transport, "claim_completions", claim_completions)
    monkeypatch.setattr(transport, "acknowledge_references", no_ack)
    monkeypatch.setattr(lifecycle, "claim_due_completions", claim_due)
    monkeypatch.setattr(lifecycle, "_process_completion", process_completion)
    consumers = [
        asyncio.create_task(
            lifecycle.consume_completions(make_chat(), db_session_factory, poll_seconds=0.01)
        )
        for _ in range(4)
    ]
    observed = set()
    try:
        for _ in range(4):
            observed.add(await asyncio.wait_for(entered.get(), 1))
        assert len(observed) == 4 and maximum == 4
        release.set()
        async with asyncio.timeout(1):
            while active:
                await asyncio.sleep(0)
    finally:
        release.set()
        for consumer in consumers:
            consumer.cancel()
        await asyncio.gather(*consumers, return_exceptions=True)

    assert not remaining and active == 0
    assert worker.completion_in_flight.active == 0
    assert worker.completion_in_flight.waiting == 0


async def test_receivers_and_separate_ack_worker_all_run_at_once(
    db_session_factory, monkeypatch
):
    from app.config import get_settings
    from app.services.character import chat_svc_lifecycle as transport
    from app.services.conversation import finalization_worker as worker

    async with db_session_factory() as db:
        identity, _, _, body = await prepared(db)
        event = await completion_for(db, identity, body)
        claim, _ = await lifecycle.claim_completion(
            db, event=event, now=NOW + timedelta(seconds=3), lease_seconds=90
        )
        assert await lifecycle.apply_completion(
            db, claim=claim, event=event, now=NOW + timedelta(seconds=4)
        ) == "succeeded"
        await db.commit()

    monkeypatch.setattr(get_settings(), "call_finalization_concurrency", 4)
    release = asyncio.Event()
    all_transport_active = asyncio.Event()
    ack_committed = asyncio.Event()
    active = maximum = ack_requests = 0

    async def hold_transport():
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        if active == 5:
            all_transport_active.set()
        try:
            await release.wait()
        finally:
            active -= 1

    async def acknowledge_references(chat, references):
        nonlocal ack_requests
        ack_requests += 1
        assert references == (event.acknowledgement(),)
        await hold_transport()
        return (event.operationId,)

    async def claim_completions(chat, *, limit):
        assert limit == 20
        await hold_transport()
        return ()

    monkeypatch.setattr(transport, "acknowledge_references", acknowledge_references)
    monkeypatch.setattr(transport, "claim_completions", claim_completions)
    original_flush = lifecycle.flush_acknowledgements

    async def flush_acknowledgements(chat, session_factory):
        await original_flush(chat, session_factory)
        if ack_requests:
            ack_committed.set()

    monkeypatch.setattr(lifecycle, "flush_acknowledgements", flush_acknowledgements)
    consumers = [
        asyncio.create_task(
            lifecycle.consume_completions(
                make_chat(),
                db_session_factory,
                poll_seconds=0.01,
                flush_acks=index == 0,
            )
        )
        for index in range(4)
    ]
    consumers.append(asyncio.create_task(lifecycle.consume_completion_acks(
        make_chat(),
        db_session_factory, poll_seconds=0.01)))
    try:
        await asyncio.wait_for(all_transport_active.wait(), 1)
        # Four completion receivers and the separate ACK loop run at once. No
        # shared permit makes that true any more; the fixed task count does.
        assert active == maximum == 5
        assert worker.completion_in_flight.active == 4
        assert ack_requests == 1
        release.set()
        await asyncio.wait_for(ack_committed.wait(), 1)
        async with asyncio.timeout(1):
            while active:
                await asyncio.sleep(0)
    finally:
        release.set()
        for consumer in consumers:
            consumer.cancel()
        await asyncio.gather(*consumers, return_exceptions=True)

    assert ack_requests == 1
    assert worker.completion_in_flight.active == 0


async def test_unknown_completion_event_is_released_from_consumer_memory(
    db_session_factory, monkeypatch
):
    from app.services.character import chat_svc_lifecycle as transport

    async with db_session_factory() as db:
        identity, _, _, body = await prepared(db)
        original = await completion_for(db, identity, body)
    holder = [original.model_copy(update={"operationId": "unknown-operation"})]
    retained = weakref.ref(holder[0])
    claimed_empty = asyncio.Event()

    async def claim_completions(chat, *, limit):
        assert limit == 20
        if holder:
            return (holder.pop(),)
        claimed_empty.set()
        return ()

    async def no_ack(chat, _references):
        pytest.fail("unknown completion must not be acknowledged")

    monkeypatch.setattr(transport, "claim_completions", claim_completions)
    monkeypatch.setattr(transport, "acknowledge_references", no_ack)
    consumer = asyncio.create_task(
        lifecycle.consume_completions(
            make_chat(),
            db_session_factory, poll_seconds=0.01, flush_acks=False
        )
    )
    try:
        await asyncio.wait_for(claimed_empty.wait(), 1)
        gc.collect()
        assert retained() is None
    finally:
        consumer.cancel()
        with pytest.raises(asyncio.CancelledError):
            await consumer


async def test_receiver_can_win_before_acceptance_response_without_reopening_call(db):
    identity, call, sender, body = await prepared(db)
    event = await completion_for(db, identity, body)
    receiver, _ = await lifecycle.claim_completion(
        db, event=event, now=NOW + timedelta(seconds=3), lease_seconds=90
    )
    assert receiver is not None
    assert (
        await lifecycle.apply_completion(
            db, claim=receiver, event=event, now=NOW + timedelta(seconds=4)
        )
        == "succeeded"
    )
    assert not await lifecycle.mark_dispatched(
        db,
        claim=sender,
        operation_id=body["operationId"],
        now=NOW + timedelta(seconds=5),
    )
    assert (await f.read_call_state(db, call_id=call.id)).completed


async def test_verified_abandoned_close_converges_after_end_promotes_request_version(db):
    identity, call, event = await prepared_abandoned_close(db)
    row = await db.get(ChatRunFinalization, identity.run_id)
    dispatched_version = row.request_version
    pending = await f.request_call_end(
        db,
        member_id=identity.member_id,
        call_id=call.id,
        now=NOW + timedelta(seconds=4),
    )
    assert not pending.completed
    assert row.request_version > dispatched_version and row.force_finalize

    claim, applied = await lifecycle.claim_completion(
        db, event=event, now=NOW + timedelta(seconds=5), lease_seconds=90
    )
    assert claim is not None and not applied
    assert await lifecycle.apply_completion(
        db, claim=claim, event=event, now=NOW + timedelta(seconds=6)
    ) == "succeeded"
    await db.commit()

    state = await f.read_call_state(db, call_id=call.id)
    assert state.completed and state.settlement is None
    assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == 0
    assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 1
    assert row.state == "succeeded" and row.close_without_settlement
    assert row.lifecycle_result_digest == event.resultDigest


async def test_verified_abandoned_close_waits_for_pending_accepted_reference(db):
    identity, call, event = await prepared_abandoned_close(db)
    room = await db.scalar(select(ChattingRoom))
    db.add(
        ChatStreamTurn(
            member_id=identity.member_id,
            character_id=identity.character_id,
            chatting_room_id=room.id,
            video_chatting_id=call.id,
            client_message_id="accepted-before-close",
            user_message="",
            chat_svc_run_id=identity.run_id,
            status="pending",
            reconcile_available_at=NOW + timedelta(seconds=30),
        )
    )
    await db.flush()
    claim, _ = await lifecycle.claim_completion(
        db, event=event, now=NOW + timedelta(seconds=4), lease_seconds=90
    )

    assert await lifecycle.apply_completion(
        db, claim=claim, event=event, now=NOW + timedelta(seconds=5)
    ) == "deferred"
    row = await db.get(ChatRunFinalization, identity.run_id)
    assert row.state == "pending"
    assert row.last_error_code == "GENERATION_PENDING"
    assert row.lifecycle_result_digest is None
    assert row.lifecycle_ack_pending_token is None
    assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 0


async def test_end_after_acked_abandoned_close_is_idempotent_and_unjudged(db):
    identity, call, event = await prepared_abandoned_close(db)
    claim, _ = await lifecycle.claim_completion(
        db, event=event, now=NOW + timedelta(seconds=4), lease_seconds=90
    )
    assert await lifecycle.apply_completion(
        db, claim=claim, event=event, now=NOW + timedelta(seconds=5)
    ) == "succeeded"
    await lifecycle.mark_acknowledged(
        db, acknowledgement=event.acknowledgement(), now=NOW + timedelta(seconds=6)
    )
    await db.commit()
    assert call.status == "active"

    state = await f.request_call_end(
        db,
        member_id=identity.member_id,
        call_id=call.id,
        now=NOW + timedelta(seconds=7),
    )
    repeated = await f.request_call_end(
        db,
        member_id=identity.member_id,
        call_id=call.id,
        now=NOW + timedelta(seconds=8),
    )
    assert state.completed and repeated == state and state.settlement is None
    assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == 0
    assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 1


async def test_unverified_finite_close_flags_do_not_bypass_legacy_end_guard(db):
    _, identity, call = await seed(db)
    row = await db.get(ChatRunFinalization, identity.run_id)
    row.state = "succeeded"
    row.close_without_settlement = True
    row.completed_at = NOW
    await db.flush()

    state = await f.request_call_end(
        db,
        member_id=identity.member_id,
        call_id=call.id,
        now=NOW + timedelta(seconds=1),
    )
    assert not state.completed and state.settlement is None
    assert call.status == "active"
    assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 0


async def test_pending_durable_command_uses_short_delivery_after_flag_rollback(
    db, db_session_factory, monkeypatch
):
    from app.config import get_settings
    from app.services.conversation import finalization_worker as worker
    from app.services.character import chat_svc
    from app.services.character import chat_svc_lifecycle as transport

    identity, call, claim, body = await prepared(db)
    await f.record_retry(
        db, claim=claim, error_code="LOST_RESPONSE", now=NOW + timedelta(seconds=3)
    )
    retry = await f.claim_due(db, now=NOW + timedelta(seconds=20), lease_seconds=90)
    await db.commit()
    monkeypatch.setattr(get_settings(), "chat_lifecycle_commands_enabled", False)
    sent = []

    async def accept(chat, member_id, run_id, request):
        sent.append((member_id, run_id, request))
        return "WAITING_ASSESSMENT"

    async def forbidden(*args, **kwargs):
        raise AssertionError("a durable command cannot fall back to blocking finalize")

    monkeypatch.setattr(transport, "send_command", accept)
    monkeypatch.setattr(chat_svc, "finalize_run", forbidden)
    assert await worker.process_claim(make_chat(), db_session_factory, retry) == "deferred"
    assert sent == [(identity.member_id, identity.run_id, body)]
    await db.refresh(call)
    assert call.status == "active"


async def test_failed_remote_acceptance_stays_retryable_and_observable(
    db, db_session_factory, monkeypatch
):
    from app.services.character import chat_svc_lifecycle as transport

    identity, _, claim, _ = await prepared(db)

    async def failed(*args, **kwargs):
        return "FAILED"

    monkeypatch.setattr(transport, "send_command", failed)
    assert await lifecycle.dispatch_claim(make_chat(), db_session_factory, claim) == "retry"
    row = await db.get(ChatRunFinalization, identity.run_id, populate_existing=True)
    assert row.lifecycle_dispatched_at is None
    assert row.last_error_code == "LIFECYCLE_REMOTE_FAILED"
    assert row.state == "pending"


@pytest.mark.parametrize(
    ("event_driven", "commit_bound"),
    [(True, 2), (False, 4)],
    ids=["event_driven", "sweep"],
)
async def test_a_settled_acceptance_is_applied_through_the_receive_path_at_once(
    db, db_session_factory, monkeypatch, event_driven, commit_bound
):
    """Chat answered 200 with the leased result: no consumer, no poll, same fences."""
    from app.config import get_settings
    from app.services.character import chat_svc_lifecycle as transport

    identity, call, claim, body = await prepared(db)
    event = await completion_for(db, identity, body)

    async def settled(chat, member_id, run_id, request):
        assert (member_id, run_id, request) == (identity.member_id, identity.run_id, body)
        return transport.CommandAcceptance("SUCCEEDED", event)

    monkeypatch.setattr(transport, "send_command", settled)
    # Event-driven recovery has no sweep between the barrier and the settlement,
    # so both run in one transaction; the sweep path keeps its separate session.
    monkeypatch.setattr(get_settings(), "chat_event_driven_recovery_enabled", event_driven)
    with count_commits(db_session_factory) as commits:
        assert await lifecycle.dispatch_claim(make_chat(), db_session_factory, claim) == "succeeded"
    # Event-driven: one admission transaction (mark + receive + claim) and one
    # transaction for the closed-reconciliation barrier plus apply. Three before
    # this task on this path; the request read has none, and this event carries
    # no runState, so no run-event transaction runs. Sweep (the config default):
    # the barrier, the readiness sweep and the apply keep their own sessions,
    # so four.
    assert len(commits) <= commit_bound, len(commits)

    async with db_session_factory() as fresh:
        assert (await f.read_call_state(fresh, call_id=call.id)).completed
        row = await fresh.get(ChatRunFinalization, identity.run_id)
        assert row.lifecycle_dispatched_at is not None
        assert row.lifecycle_result_digest == event.resultDigest
        assert row.lifecycle_applied_at is not None
        # The lease Chat handed over is what the ACK lane will retire.
        assert row.lifecycle_ack_pending_token == event.claimToken
        assert row.lifecycle_acknowledged_at is None
        assert await fresh.scalar(select(func.count()).select_from(MemberStageSettlement)) == 1


async def test_a_settled_acceptance_applies_the_run_state_kept_from_an_earlier_proof(
    db, db_session_factory, monkeypatch
):
    """A legacy redelivery without runState must still apply the stored one."""
    from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt as Receipt
    from app.services.character import chat_svc_lifecycle as transport
    from tests.test_completion_inbox import with_state

    identity, call, claim, body = await prepared(db)
    data = (await completion_for(db, identity, body)).model_dump(mode="json")
    data["result"].update(cutoffTurn=0, assessedThroughTurn=0)
    data["resultDigest"] = digest(data["result"])
    event = Completion.model_validate(data)
    bundled = with_state(event)
    row = await db.get(ChatRunFinalization, identity.run_id)
    row.lifecycle_completion_payload = bundled.model_dump(mode="json")
    await db.commit()

    async def settled(*args, **kwargs):
        return transport.CommandAcceptance("SUCCEEDED", event)

    monkeypatch.setattr(transport, "send_command", settled)
    assert await lifecycle.dispatch_claim(make_chat(), db_session_factory, claim) == "succeeded"

    async with db_session_factory() as fresh:
        assert (await f.read_call_state(fresh, call_id=call.id)).completed
        receipt = await fresh.get(Receipt, bundled.runState["eventId"])
        assert receipt is not None and receipt.state == "applied"


async def test_a_settled_acceptance_that_cannot_apply_yet_is_kept_as_durable_proof(
    db, db_session_factory, monkeypatch
):
    from app.services.character import chat_svc_lifecycle as transport
    from app.services.chat_stream.reconcile_schedule import SweepResult
    from app.services.conversation import finalization_worker as worker

    identity, call, claim, body = await prepared(db)
    event = await completion_for(db, identity, body)

    async def settled(*args, **kwargs):
        return transport.CommandAcceptance("SUCCEEDED", event)

    async def unfinished(*args, **kwargs):
        return SweepResult(True, NOW + timedelta(seconds=30))

    monkeypatch.setattr(transport, "send_command", settled)
    monkeypatch.setattr(worker, "_completed_turns_available", unfinished)
    assert await lifecycle.dispatch_claim(make_chat(), db_session_factory, claim) == "deferred"

    async with db_session_factory() as fresh:
        assert not (await f.read_call_state(fresh, call_id=call.id)).completed
        row = await fresh.get(ChatRunFinalization, identity.run_id)
        # Received and stored, so a later pass applies it without another POST.
        assert row.lifecycle_completion_payload is not None
        assert row.lifecycle_applied_at is None
        assert row.last_error_code == "GENERATION_PENDING"
async def test_an_end_request_dispatches_its_own_command_and_returns_settled(
    db, db_session_factory, monkeypatch
):
    """The whole end path on one request: intent, inline dispatch, settled answer.

    No fixed consumer runs and no observer is registered, so if the request did
    not perform the dispatch itself it could only come back unsettled.
    """
    from app.config import get_settings
    from app.services.character import chat_svc_lifecycle as transport
    from app.services.conversation import service

    _, identity, call = await seed(db)
    (await db.get(Character, identity.character_id)).chat_enabled = True
    await db.commit()
    character_uid = await db.scalar(
        select(Character.character_uid).where(Character.id == identity.character_id)
    )
    monkeypatch.setattr(get_settings(), "chat_lifecycle_commands_enabled", True)
    monkeypatch.setattr(get_settings(), "chat_event_driven_recovery_enabled", False)

    async def exhausted(chat, member_id, run_id):
        return transport.LifecycleStatus(
            runId=run_id, characterUid=character_uid, chapterUid=identity.stage_uid,
            status="ACTIVE", turnLimit=10, usedTurns=10, remainingTurns=0,
        )

    sent = []

    async def settled(chat, member_id, run_id, request):
        sent.append(request["operationId"])
        return transport.CommandAcceptance(
            "SUCCEEDED", await completion_for(db, identity, request)
        )

    monkeypatch.setattr(transport, "read_status", exhausted)
    monkeypatch.setattr(transport, "send_command", settled)

    async with db_session_factory() as request_db:
        ended = await service.end_call(make_chat(), request_db, member_id=identity.member_id, call_id=call.id)

    assert ended.call.status == "ended"
    assert ended.reason_codes == ("GOOD",)
    assert len(sent) == 1
    async with db_session_factory() as fresh:
        assert (await f.read_call_state(fresh, call_id=call.id)).completed
        row = await fresh.get(ChatRunFinalization, identity.run_id)
        assert row.lifecycle_applied_at is not None
