"""Durable run jobs separate automatic settlement from explicit call closure."""

import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from app.errors import DomainError
from sqlalchemy import func, select

from app.models import ChattingHistory, ChattingRoom, MemberCharacter, VideoChatting
from tests.services.test_apply_settlement import _CHAPTER, _pair
from tests.chat_clients import make_chat

pytestmark = pytest.mark.asyncio
NOW = datetime(2035, 1, 1, tzinfo=timezone.utc)


async def seed(db):
    from app.services.conversation import finalization as f
    from app.services.conversation.finalization_types import RunIdentity

    mid, cid = await _pair(db)
    pair = await db.scalar(select(MemberCharacter))
    room = ChattingRoom(member_id=mid, character_id=cid, member_character_id=pair.id)
    call = VideoChatting(
        member_id=mid,
        character_id=cid,
        member_character_id=pair.id,
        status="active",
        started_at=NOW,
        mission_stage=1,
    )
    db.add_all([room, call])
    await db.flush()
    identity = RunIdentity(
        "run-A",
        mid,
        cid,
        _CHAPTER,
    )
    await f.create_call_intent(db, call_id=call.id)
    await f.bind_call_run(db, call_id=call.id, identity=identity)
    return f, identity, call


async def test_automatic_settlement_does_not_close_call_but_explicit_end_uses_cache(db):
    from app.models.chatting.call_finalization_intent import CallFinalizationIntent
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from app.services.character.chat_svc import Settlement

    f, identity, call = await seed(db)
    await f.request_run(db, run_id=identity.run_id, force=False, turn_no=10)
    claim = await f.claim_due(db, now=NOW + timedelta(seconds=1), lease_seconds=90)
    outcome = await f.ingest_settlement(
        db,
        claim=claim,
        remote=Settlement(
            passed=True,
            affinity_score=14,
            affinity_target=60,
            reason_codes=("GOOD",),
            dialogue="yes",
            run_id=identity.run_id,
            stage_uid=identity.stage_uid,
        ),
        now=NOW + timedelta(seconds=2),
    )
    assert outcome == "succeeded"
    intent = await db.get(CallFinalizationIntent, call.id)
    assert call.status == "active" and call.ended_at is None
    assert intent.end_requested_at is None and intent.completed_at is None
    assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 0
    state = await f.request_call_end(
        db,
        member_id=identity.member_id,
        call_id=call.id,
        now=NOW + timedelta(seconds=3),
    )
    assert state.completed and state.settlement.reason_codes == ("GOOD",)
    assert call.status == "ended" and call.mission_cleared is True
    marker = await db.scalar(select(ChattingHistory))
    assert (
        marker.occurred_at.replace(tzinfo=timezone.utc)
        == call.ended_at.replace(tzinfo=timezone.utc)
        and intent.call_end_history_id == marker.id
    )
    again = await f.request_call_end(
        db,
        member_id=identity.member_id,
        call_id=call.id,
        now=NOW + timedelta(seconds=4),
    )
    assert again == state
    assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 1
    assert (await db.get(ChatRunFinalization, identity.run_id)).state == "succeeded"


async def test_end_before_binding_finishes_empty_call_and_fences_late_binding(db):
    from app.models.chatting.call_finalization_intent import CallFinalizationIntent
    from app.models.chatting.chat_run_finalization import ChatRunFinalization

    f, identity, call = await seed(db)
    intent = await db.get(CallFinalizationIntent, call.id)
    intent.run_id = None
    await db.flush()
    state = await f.request_call_end(
        db, member_id=identity.member_id, call_id=call.id, now=NOW
    )
    assert state.completed and state.run_id is None
    await db.commit()
    with pytest.raises(ValueError, match="CALL_ALREADY_COMPLETED"):
        await f.bind_call_run(db, call_id=call.id, identity=identity)
    job = await db.get(ChatRunFinalization, identity.run_id)
    assert not job.force_finalize and job.state == "idle"
    assert intent.end_requested_at is not None


async def test_identity_fields_are_immutable(db):
    f, identity, call = await seed(db)
    for changed in [
        replace(identity, member_id=identity.member_id + 1),
        replace(identity, stage_uid=uuid.uuid4()),
    ]:
        with pytest.raises(ValueError):
            await f.register_run(db, identity=changed)
    with pytest.raises(ValueError):
        await f.bind_call_run(
            db, call_id=call.id, identity=replace(identity, run_id="run-B")
        )


async def test_expired_lease_reclaimed_and_old_token_cannot_apply_or_release(db):
    from app.services.character.chat_svc import Settlement

    f, identity, call = await seed(db)
    await f.request_run(db, run_id=identity.run_id, force=True)
    first = await f.claim_due(db, now=NOW + timedelta(seconds=1), lease_seconds=1)
    second = await f.claim_due(db, now=NOW + timedelta(seconds=3), lease_seconds=90)
    assert first.lease_token != second.lease_token and second.attempt_count == 2
    assert (
        await f.record_retry(
            db, claim=first, error_code="OLD", now=NOW + timedelta(seconds=4)
        )
        == "lease_lost"
    )
    assert (
        await f.finish_check(db, claim=first, now=NOW + timedelta(seconds=4))
        == "lease_lost"
    )
    assert (
        await f.ingest_settlement(
            db,
            claim=first,
            remote=Settlement(
                True, run_id=identity.run_id, stage_uid=identity.stage_uid
            ),
            now=NOW + timedelta(seconds=4),
        )
        == "lease_lost"
    )


async def test_explicit_end_during_nonexhausted_check_cannot_be_lost(db):
    from app.models.chatting.chat_run_finalization import ChatRunFinalization

    f, identity, call = await seed(db)
    await f.request_run(db, run_id=identity.run_id, force=False, turn_no=1)
    claim = await f.claim_due(db, now=NOW + timedelta(seconds=1), lease_seconds=90)
    await f.request_call_end(
        db,
        member_id=identity.member_id,
        call_id=call.id,
        now=NOW + timedelta(seconds=2),
    )
    await f.finish_check(db, claim=claim, now=NOW + timedelta(seconds=3))
    row = await db.get(ChatRunFinalization, identity.run_id)
    assert row.state == "pending" and row.force_finalize and row.request_version == 2


async def test_a_late_run_moves_no_affinity_and_does_not_pull_the_stage_back(db):
    """뒤늦게 도착한 앞 챕터 정산은 단계를 되돌리지 않는다. 축은 이제 아예 움직이지 않는다."""
    from app.services.character.chat_svc import Settlement

    f, identity, call = await seed(db)
    pair = await db.scalar(select(MemberCharacter))
    pair.cleared_stage_count = 2
    await f.request_run(db, run_id=identity.run_id, force=True)
    claim = await f.claim_due(db, now=NOW + timedelta(seconds=1), lease_seconds=90)
    await f.ingest_settlement(
        db,
        claim=claim,
        remote=Settlement(
            True,
            run_id=identity.run_id,
            stage_uid=identity.stage_uid,
        ),
        now=NOW + timedelta(seconds=2),
    )
    # 쌍 단위 affinity 컬럼은 은퇴했으므로 단계가 되돌아가지 않는 계약만 확인한다.
    assert pair.cleared_stage_count == 2


@pytest.mark.parametrize(
    "attempt,seconds", [(1, 1), (2, 2), (6, 32), (7, 60), (100, 60)]
)
async def test_retry_backoff_is_bounded_not_exhausted(db, attempt, seconds):
    from app.models.chatting.chat_run_finalization import ChatRunFinalization

    f, identity, call = await seed(db)
    await f.request_run(db, run_id=identity.run_id, force=True)
    claim = await f.claim_due(db, now=NOW + timedelta(seconds=1), lease_seconds=90)
    row = await db.get(ChatRunFinalization, identity.run_id)
    row.attempt_count = attempt
    row.failure_count = attempt - 1
    await f.record_retry(
        db,
        claim=replace(claim, attempt_count=attempt),
        error_code="UNAVAILABLE",
        now=NOW + timedelta(seconds=2),
    )
    assert row.state == "pending" and row.available_at == NOW + timedelta(
        seconds=2 + seconds
    )


async def test_admission_keeps_original_call_on_replay(db):
    from app.services.chat_stream.ledger import ChatStreamLedger

    f, identity, call = await seed(db)
    room = await db.scalar(select(ChattingRoom))
    kwargs = dict(
        member_id=identity.member_id,
        character_id=identity.character_id,
        chatting_room_id=room.id,
        client_message_id="client-A",
        user_message="hello",
    )
    original = await ChatStreamLedger.admit(db, **kwargs)
    assert original.turn.video_chatting_id == call.id
    call.status = "ended"
    other = VideoChatting(
        member_id=call.member_id,
        character_id=call.character_id,
        member_character_id=call.member_character_id,
        status="active",
        started_at=NOW,
    )
    db.add(other)
    await db.flush()
    replay = await ChatStreamLedger.admit(db, **kwargs)
    assert not replay.created and replay.turn.video_chatting_id == call.id
    with pytest.raises(DomainError) as error:
        await f.bind_admitted_run(db, turn_id=original.turn.id, identity=identity)
    assert error.value.status_code == 409
    assert original.turn.chat_svc_run_id is None


@pytest.mark.parametrize("action", ["start", "abandon"])
async def test_accepted_end_blocks_conflicting_lifecycle(db, action):

    from app.services.conversation import service

    f, identity, call = await seed(db)
    await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=NOW)
    await db.commit()
    with pytest.raises(DomainError) as raised:
        if action == "start":
            await service.start_call(
                make_chat(),
                db, member_id=identity.member_id, character_id=identity.character_id
            )
        else:
            await service.abandon_call(
                db, member_id=identity.member_id, call_id=call.id
            )
    assert raised.value.status_code == 409
    assert raised.value.detail["code"] == "CALL_FINALIZATION_IN_PROGRESS"
    assert call.status == "active"


async def test_abandon_commits_exact_run_cleanup_before_return(db, monkeypatch):
    from app.models import Character, ChatRunFinalization
    from app.services.conversation import service

    f, identity, call = await seed(db)
    (await db.get(Character, identity.character_id)).chat_enabled = True
    await db.commit()
    seen = []

    async def close(chat, mid, rid):
        assert not db.in_transaction()
        seen.append(rid)
        return False

    monkeypatch.setattr("app.services.character.chat_svc.close_run_on_exit", close)
    await service.abandon_call(db, member_id=identity.member_id, call_id=call.id)
    assert seen == [] and call.status == "ended"
    job = await db.get(ChatRunFinalization, identity.run_id)
    assert job.state == "pending" and job.close_without_settlement
    state = await f.request_call_end(
        db, member_id=identity.member_id, call_id=call.id, now=NOW
    )
    assert state.completed


async def test_terminal_job_and_history_rollback_together(
    db_session_factory, monkeypatch
):
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from app.models.chatting.chat_stream_turn import ChatStreamTurn
    from app.services.chat_stream.ledger import ChatStreamLedger
    from app.services.chat_stream.persistence import persist_terminal_attempt
    from app.services.chat_stream.types import (
        GenerationExecutionMode,
    )

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        room = await db.scalar(select(ChattingRoom))
        admitted = await ChatStreamLedger.admit(
            db,
            member_id=identity.member_id,
            character_id=identity.character_id,
            chatting_room_id=room.id,
            client_message_id="atomic-turn",
            user_message="hello",
        )
        await f.bind_admitted_run(db, turn_id=admitted.turn.id, identity=identity)
        turn_id = admitted.turn.id
        await db.commit()
    from app.services.chat_stream.types import NormalizedStreamFrame

    frame = NormalizedStreamFrame(
        event="output_ready",
        event_id=2,
        generation_job_id="job-1",
        attempt=1,
        terminal=True,
        data={"turnNo": 10, "segments": [{"text": "reply"}]},
        raw=b"",
    )
    real = f.request_terminal_check

    async def broken(*args, **kwargs):
        await real(*args, **kwargs)
        raise RuntimeError("after enqueue")

    monkeypatch.setattr(f, "request_terminal_check", broken)
    with pytest.raises(RuntimeError, match="after enqueue"):
        await persist_terminal_attempt(
            db_session_factory,
            turn_id,
            frame,
            occurred_at=NOW,
            run_id="run-A",
            execution_mode=GenerationExecutionMode.INLINE,
        )
    async with db_session_factory() as db:
        assert (await db.get(ChatStreamTurn, turn_id)).status == "pending"
        # The pre-dispatch check survives; the terminal's extra request rolled back.
        assert (await db.get(ChatRunFinalization, "run-A")).request_version == 1
        assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 0
    monkeypatch.setattr(f, "request_terminal_check", real)
    first = await persist_terminal_attempt(
        db_session_factory,
        turn_id,
        frame,
        occurred_at=NOW,
        run_id="run-A",
        execution_mode=GenerationExecutionMode.INLINE,
    )
    second = await persist_terminal_attempt(
        db_session_factory,
        turn_id,
        frame,
        occurred_at=NOW,
        run_id="run-A",
        execution_mode=GenerationExecutionMode.INLINE,
    )
    assert first.persistence.value == "new" and second.persistence.value == "replay"
    async with db_session_factory() as db:
        assert (await db.get(ChatRunFinalization, "run-A")).request_version == 2


async def test_free_chat_end_persists_intent_and_blocks_new_messages(db):
    from app.models import CallFinalizationIntent, CharacterStage, ChatRunFinalization

    f, identity, call = await seed(db)
    chapter = await db.scalar(
        select(CharacterStage).where(
            CharacterStage.stage_uid == identity.stage_uid
        )
    )
    chapter.turn_limit = None
    chapter.mode = "FREE_CHAT"
    state = await f.request_call_end(
        db, member_id=identity.member_id, call_id=call.id, now=NOW
    )
    assert not state.completed
    assert (await db.get(CallFinalizationIntent, call.id)).end_requested_at is not None
    assert (await db.get(ChatRunFinalization, identity.run_id)).state == "pending"


async def test_cached_result_closes_exact_call_after_later_call_started(db):
    from app.services.character.chat_svc import Settlement

    f, identity, call = await seed(db)
    later = VideoChatting(
        member_id=call.member_id,
        character_id=call.character_id,
        member_character_id=call.member_character_id,
        status="active",
        started_at=NOW,
    )
    db.add(later)
    await db.flush()
    await f.request_call_end(db, member_id=call.member_id, call_id=call.id, now=NOW)
    claim = await f.claim_due(db, now=NOW + timedelta(seconds=1), lease_seconds=90)
    await f.ingest_settlement(
        db,
        claim=claim,
        remote=Settlement(
            True, run_id=identity.run_id, stage_uid=identity.stage_uid
        ),
        now=NOW + timedelta(seconds=2),
    )
    assert (
        call.status == "ended" and later.status == "active" and later.ended_at is None
    )


async def test_a_settlement_records_affinity_without_a_baseline_conflict(db):
    """정산이 챕터 점수와 목표를 원장 행에 남기고, 단계 상승도 함께 한다."""
    from app.models import ChatRunFinalization
    from app.services.character.chat_svc import Settlement

    f, identity, call = await seed(db)
    job = await db.get(ChatRunFinalization, identity.run_id)
    pair = await db.scalar(select(MemberCharacter))
    await f.request_run(db, run_id=identity.run_id, force=True)
    claim = await f.claim_due(db, now=NOW + timedelta(seconds=1), lease_seconds=90)
    await f.ingest_settlement(
        db,
        claim=claim,
        remote=Settlement(
            True,
            affinity_score=42,
            affinity_target=60,
            run_id=identity.run_id,
            stage_uid=identity.stage_uid,
        ),
        now=NOW + timedelta(seconds=2),
    )
    assert pair.cleared_stage_count == 1
    # 점수는 절대값으로 덮어쓰고 목표는 offset 에 더한다. 인메모리 인스턴스도 함께 갱신된다.
    assert pair.affinity_score == 42 and pair.affinity_offset == 60
    assert job.state == "succeeded" and job.last_error_code is None
    assert job.settlement["affinity_score"] == 42
    assert job.settlement["affinity_target"] == 60
    # 은퇴한 4축은 새 정산 기록에 남기지 않는다 — 과거 원장 행만 그 값을 든다.
    assert "axes" not in job.settlement


@pytest.mark.usefixtures("finalization_runtime")
async def test_start_waits_for_pinned_prior_settlement_before_mission_stage(
    db, monkeypatch
):
    from app.models import CallFinalizationIntent, Character
    from app.services.character.chat_svc import Settlement
    from app.services.conversation import service

    f, identity, call = await seed(db)
    (await db.get(Character, identity.character_id)).chat_enabled = True
    room = await db.scalar(select(ChattingRoom))
    db.add(
        ChattingHistory(
            chatting_room_id=room.id,
            sender_type="user",
            message_type="text",
            content="hello",
            created_at=NOW,
            occurred_at=NOW,
        )
    )
    await db.commit()
    requested = []

    async def complete(chat, mid, rid):
        assert not db.in_transaction()
        requested.append(rid)
        return Settlement(True, run_id=rid, stage_uid=identity.stage_uid)

    monkeypatch.setattr("app.services.character.chat_svc.finalize_run", complete)
    # chat-svc 가 이미 닫은 run 이다 — 이어하기 대상이 아니므로 정산 뒤 새 통화다.
    monkeypatch.setattr(
        "app.services.character.chat_svc.run_liveness",
        _liveness({"chapter": {"status": "COMPLETED", "turnLimit": 10}, "turn": {"used": 10, "remaining": 0}}),
    )
    later = await service.start_call(
        make_chat(),
        db, member_id=identity.member_id, character_id=identity.character_id
    )
    assert requested == ["run-A"] and later.id != call.id and later.mission_stage == 2
    intent = await db.get(CallFinalizationIntent, call.id)
    assert intent.end_requested_at is None and intent.completed_at is None
    markers = list(
        await db.scalars(
            select(ChattingHistory).where(ChattingHistory.message_type == "call_end")
        )
    )
    await db.refresh(call)
    assert [m.video_chatting_id for m in markers] == [call.id]
    assert markers[0].occurred_at.replace(tzinfo=timezone.utc) == call.ended_at.replace(tzinfo=timezone.utc)


@pytest.mark.usefixtures("finalization_runtime")
async def test_start_resets_free_chat_with_pinned_unjudged_close(db, monkeypatch):
    from app.models import Character, CharacterStage, ChatRunFinalization
    from app.services.conversation import service

    f, identity, call = await seed(db)
    (await db.get(Character, identity.character_id)).chat_enabled = True
    chapter = await db.scalar(
        select(CharacterStage).where(
            CharacterStage.stage_uid == identity.stage_uid
        )
    )
    chapter.mode = "FREE_CHAT"
    chapter.turn_limit = None
    room = await db.scalar(select(ChattingRoom))
    db.add(
        ChattingHistory(
            chatting_room_id=room.id,
            sender_type="user",
            message_type="text",
            content="hello",
            created_at=NOW,
            occurred_at=NOW,
        )
    )
    character_uid = (await db.get(Character, identity.character_id)).character_uid
    await db.commit()
    requested = []

    async def close(chat, mid, rid):
        assert not db.in_transaction()
        requested.append(rid)
        return True

    async def read(*args, **kwargs):
        return {
            "runId": identity.run_id,
            "chapterUid": str(identity.stage_uid),
            "characterUid": str(character_uid),
            "chapter": {
                "status": "COMPLETED" if requested else "ACTIVE",
                "turnLimit": None,
            },
            "turn": {"used": 1, "remaining": None},
        }

    monkeypatch.setattr("app.services.character.chat_svc._run_body", read)
    monkeypatch.setattr("app.services.character.chat_svc.close_run_on_exit", close)
    # chat-svc 가 이미 닫은 FREE_CHAT run 은 정리 요청을 고정하고 새 통화를 연다.
    monkeypatch.setattr(
        "app.services.character.chat_svc.run_liveness",
        _liveness({"chapter": {"status": "COMPLETED", "turnLimit": None}, "turn": {"used": 1, "remaining": None}}),
    )
    later = await service.start_call(
        make_chat(),
        db, member_id=identity.member_id, character_id=identity.character_id
    )
    assert requested == ["run-A"] and later.id != call.id
    assert (await db.get(ChatRunFinalization, identity.run_id)).state == "idle"
    marker = await db.scalar(
        select(ChattingHistory).where(
            ChattingHistory.video_chatting_id == call.id,
            ChattingHistory.message_type == "call_end",
        )
    )
    await db.refresh(call)
    assert call.status == "ended" and marker is not None
    assert marker.occurred_at.replace(tzinfo=timezone.utc) == call.ended_at.replace(tzinfo=timezone.utc)


async def test_end_requests_revalidation_for_retired_unjudged_run(db):
    from app.models import CallFinalizationIntent, ChatRunFinalization

    f, identity, call = await seed(db)
    job = await db.get(ChatRunFinalization, identity.run_id)
    job.close_without_settlement = True
    await db.flush()
    state = await f.request_call_end(
        db, member_id=identity.member_id, call_id=call.id, now=NOW
    )
    assert not state.completed
    assert (await db.get(CallFinalizationIntent, call.id)).end_requested_at is not None
    assert job.state == "pending"


async def test_start_supersedes_retired_unjudged_run_without_wait_recursion(db):
    import asyncio

    from app.models import ChatRunFinalization
    from app.services.conversation import service

    f, identity, call = await seed(db)
    job = await db.get(ChatRunFinalization, identity.run_id)
    job.close_without_settlement = True
    job.last_error_code = "RUN_CLOSED_WITHOUT_SETTLEMENT"
    room = await db.scalar(select(ChattingRoom))
    db.add(
        ChattingHistory(
            chatting_room_id=room.id,
            sender_type="user",
            message_type="text",
            content="hello",
            created_at=NOW,
            occurred_at=NOW,
        )
    )
    await db.commit()
    async with asyncio.timeout(1):
        later = await service.start_call(
            make_chat(),
            db, member_id=identity.member_id, character_id=identity.character_id
        )
    assert later.id != call.id


async def test_pending_cleanup_prevents_new_call_until_remote_confirmation(
    db, monkeypatch
):

    from app.models import ChatRunFinalization
    from app.services.conversation import finalization_worker, service

    f, identity, call = await seed(db)
    call.status = "ended"
    await f.request_exact_run_cleanup(db, run_id=identity.run_id)
    await db.commit()

    async def unavailable(*args, **kwargs):
        return False

    monkeypatch.setattr(finalization_worker, "wait_for_pair", unavailable)
    with pytest.raises(DomainError) as error:
        await service.start_call(
            make_chat(),
            db, member_id=identity.member_id, character_id=identity.character_id
        )
    assert error.value.status_code == 503
    assert await db.scalar(select(func.count()).select_from(VideoChatting)) == 1
    assert (await db.get(ChatRunFinalization, identity.run_id)).state == "pending"


async def test_progress_wait_never_uses_lifetime_attempt_backoff(db):
    from app.models import ChatRunFinalization
    f, identity, _ = await seed(db)
    await f.request_run(db, run_id=identity.run_id, turn_no=1)
    row = await db.get(ChatRunFinalization, identity.run_id)
    row.attempt_count = 7
    claim = await f.claim_due(db, now=NOW, lease_seconds=90)
    outcome = await f.record_retry(db, claim=claim, error_code="GENERATION_PENDING", now=NOW)
    assert row.available_at == NOW + timedelta(seconds=1)
    assert row.failure_count == 0 and outcome == "deferred"
    await f.request_run(db, run_id=identity.run_id, turn_no=2)
    assert f._utc(row.available_at) < NOW


@pytest.mark.parametrize("code, immediate", [("GENERATION_PENDING", True), ("RUN_UNAVAILABLE", False)])
async def test_terminal_during_claim_preserved_in_retry(db, code, immediate):
    from app.models import ChatRunFinalization
    f, identity, _ = await seed(db)
    await f.request_run(db, run_id=identity.run_id, turn_no=1)
    claim = await f.claim_due(db, now=NOW, lease_seconds=90)
    await f.request_run(db, run_id=identity.run_id, turn_no=2)
    await f.record_retry(db, claim=claim, error_code=code, now=NOW)
    row = await db.get(ChatRunFinalization, identity.run_id)
    assert row.request_version > claim.claimed_version
    assert f._utc(row.available_at) == NOW + timedelta(seconds=0 if immediate else 1)
    assert row.failure_count == (0 if immediate else 1)
    retry_at, version = row.available_at, row.request_version
    await f.request_run(db, run_id=identity.run_id, turn_no=2)
    assert (row.available_at, row.request_version) == (retry_at, version)


async def test_new_terminal_preserves_real_failure_backoff_and_success_resets(db):
    from app.models import ChatRunFinalization
    f, identity, _ = await seed(db)
    await f.request_run(db, run_id=identity.run_id, turn_no=1)
    claim = await f.claim_due(db, now=NOW, lease_seconds=90)
    await f.record_retry(db, claim=claim, error_code="RUN_UNAVAILABLE", now=NOW)
    row = await db.get(ChatRunFinalization, identity.run_id)
    at = f._utc(row.available_at)
    await f.request_run(db, run_id=identity.run_id, turn_no=2)
    assert f._utc(row.available_at) == at
    next_claim = await f.claim_due(db, now=at, lease_seconds=90)
    await f.finish_check(db, claim=next_claim, now=at)
    assert row.failure_count == 0 and row.last_error_code is None


async def test_current_call_progress_is_not_a_barrier_but_end_is(db):
    f, identity, call = await seed(db)
    await f.request_run(db, run_id=identity.run_id, turn_no=1)
    assert await f.pending_barrier_run_id(db, member_id=identity.member_id, character_id=identity.character_id) is None
    await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=NOW)
    assert await f.pending_barrier_run_id(db, member_id=identity.member_id, character_id=identity.character_id) == identity.run_id


async def test_registering_a_new_run_resets_the_pair_affinity_ledger(db):
    """register_run 의 첫 등록 분기가 공략도 원장을 0점으로 되돌린다.

    첫 칩 전 창을 닫는 배선이다 — PASS 직후 목표 초과분과 실패 판의 잔여 점수가
    run 등록 시점에 걷히고, 같은 run 의 재등록은 진행 중 점수를 지우지 않는다.
    """
    from app.services.character import affinity_ledger
    from app.services.conversation.finalization_types import RunIdentity

    f, identity, _ = await seed(db)
    pair = await db.scalar(select(MemberCharacter))
    pair.affinity_score = 55
    pair.affinity_last_turn = 9
    pair.affinity_run_id = identity.run_id
    await db.flush()

    retry = RunIdentity("run-B", identity.member_id, identity.character_id, _CHAPTER)
    await f.register_run(db, identity=retry)

    pair = await db.scalar(
        select(MemberCharacter).execution_options(populate_existing=True)
    )
    assert (pair.affinity_score, pair.affinity_last_turn, pair.affinity_run_id) == (
        0,
        None,
        "run-B",
    )
    assert (
        await affinity_ledger.apply_turn_chip(
            db,
            member_id=identity.member_id,
            character_id=identity.character_id,
            run_id="run-B",
            turn_no=1,
            score=12,
        )
        is True
    )
    await f.register_run(db, identity=retry)
    pair = await db.scalar(
        select(MemberCharacter).execution_options(populate_existing=True)
    )
    assert pair.affinity_score == 12 and pair.affinity_last_turn == 1


def _liveness(body):
    from app.services.character import chat_svc

    async def read(chat, member_id, run_id):
        return chat_svc.liveness_of(body)

    return read


async def _talked_free_chat_call(db):
    """FREE_CHAT 챕터에 묶인 active 통화 + 사용자 발화 1건."""
    from app.models import Character, CharacterStage, ChatRunFinalization

    f, identity, call = await seed(db)
    (await db.get(Character, identity.character_id)).chat_enabled = True
    chapter = await db.scalar(
        select(CharacterStage).where(
            CharacterStage.stage_uid == identity.stage_uid
        )
    )
    chapter.mode = "FREE_CHAT"
    chapter.turn_limit = None
    room = await db.scalar(select(ChattingRoom))
    db.add(
        ChattingHistory(
            chatting_room_id=room.id,
            sender_type="user",
            message_type="text",
            content="hello",
            created_at=NOW,
            occurred_at=NOW,
        )
    )
    await db.commit()
    return f, identity, call, ChatRunFinalization


@pytest.mark.parametrize("winner", ["reclaimed", "settled"])
async def test_gone_observation_cannot_overwrite_new_owner_or_settlement(db, winner):
    from app.models import ChatRunFinalization
    from app.services.character.chat_svc import Settlement

    f, identity, call = await seed(db)
    await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=NOW)
    old = await f.claim_due(db, now=NOW, lease_seconds=90)
    row = await db.get(ChatRunFinalization, identity.run_id)
    row.last_error_code = f"RUN_GONE_2_{int(NOW.timestamp()) - 130}"
    await db.flush()
    if winner == "settled":
        await f.ingest_settlement(
            db, claim=old,
            remote=Settlement(True, run_id=identity.run_id, stage_uid=identity.stage_uid),
            now=NOW + timedelta(seconds=1),
        )
        observation_time = NOW + timedelta(seconds=2)
    else:
        await f.claim_due(db, now=NOW + timedelta(seconds=91), lease_seconds=90)
        observation_time = NOW + timedelta(seconds=92)
    result = await f.record_run_gone(db, claim=old, now=observation_time)
    assert result == "lease_lost"
    assert row.last_error_code != "RUN_GONE"
    if winner == "settled":
        assert row.state == "succeeded" and row.settlement["passed"] is True
        assert call.mission_cleared is True
    else:
        assert row.state == "running" and row.lease_token != old.lease_token
        assert call.status == "active"


async def test_start_resumes_live_free_chat_call(db, monkeypatch):
    """살아 있는 FREE_CHAT 통화에 다시 들어오면 같은 통화·같은 run 이다(이어하기)."""
    from app.services.character import chat_svc
    from app.services.conversation import service

    f, identity, call, ChatRunFinalization = await _talked_free_chat_call(db)
    requested = []

    async def close(chat, mid, rid):
        requested.append(rid)
        return True

    monkeypatch.setattr(chat_svc, "close_run_on_exit", close)
    monkeypatch.setattr(
        chat_svc,
        "run_liveness",
        _liveness({"chapter": {"status": "ACTIVE", "turnLimit": None}, "turn": {"used": 1, "remaining": None}}),
    )
    later = await service.start_or_resume_call(
        make_chat(),
        db, member_id=identity.member_id, character_id=identity.character_id
    )
    assert later.call.id == call.id and later.resumed is True
    assert requested == []
    job = await db.get(ChatRunFinalization, identity.run_id)
    assert job.state == "idle" and not job.close_without_settlement


async def test_start_resumes_when_run_awaits_finalize(db, monkeypatch):
    """턴을 다 쓴(RESOLVING) 판도 살아 있다 — 같은 통화로 돌아가 /end 만 남는다."""
    from app.models import Character
    from app.services.character import chat_svc
    from app.services.conversation import service

    f, identity, call = await seed(db)
    (await db.get(Character, identity.character_id)).chat_enabled = True
    await db.commit()
    requested = []

    async def complete(chat, mid, rid):
        requested.append(rid)

    monkeypatch.setattr(chat_svc, "finalize_run", complete)
    monkeypatch.setattr(
        chat_svc,
        "run_liveness",
        _liveness({"chapter": {"status": "RESOLVING", "turnLimit": 10}, "turn": {"used": 10, "remaining": 0}}),
    )
    later = await service.start_or_resume_call(
        make_chat(),
        db, member_id=identity.member_id, character_id=identity.character_id
    )
    assert later.call.id == call.id and later.resumed is True
    assert requested == []


async def test_start_resumes_optimistically_when_chat_svc_unreachable(db, monkeypatch):
    """chat-svc 조회 실패는 '모른다'다 — 판을 접지 않고 같은 통화로 돌아간다."""
    from app.models import Character
    from app.services.character import chat_svc
    from app.services.conversation import service

    f, identity, call = await seed(db)
    (await db.get(Character, identity.character_id)).chat_enabled = True
    await db.commit()
    monkeypatch.setattr(chat_svc, "run_liveness", _liveness(None))
    later = await service.start_or_resume_call(
        make_chat(),
        db, member_id=identity.member_id, character_id=identity.character_id
    )
    assert later.call.id == call.id
    # 사용자 턴 수를 모르므로 이어하기라고 단정하지 않는다.
    assert later.resumed is False
    assert await db.scalar(select(func.count()).select_from(VideoChatting)) == 1


async def test_leave_keeps_call_and_run_open_and_marks_timeline(db):
    """이탈(/leave)은 통화·run 을 그대로 두고 타임라인 마커만 남긴다."""
    from app.models import CallFinalizationIntent, ChatRunFinalization
    from app.services.conversation import service

    f, identity, call = await seed(db)
    await db.commit()
    await service.leave_call(db, member_id=identity.member_id, call_id=call.id)
    await db.commit()
    await db.refresh(call)
    assert call.status == "active" and call.ended_at is None
    intent = await db.get(CallFinalizationIntent, call.id)
    assert intent.end_requested_at is None and intent.run_id == identity.run_id
    job = await db.get(ChatRunFinalization, identity.run_id)
    assert job.state == "idle" and not job.close_without_settlement
    markers = list(
        await db.scalars(
            select(ChattingHistory).where(ChattingHistory.message_type == "call_leave")
        )
    )
    assert len(markers) == 1
    assert markers[0].video_chatting_id == call.id and markers[0].sender_type == "system"


@pytest.mark.parametrize("case", ["other_member", "ended_call"])
async def test_leave_is_a_noop_for_foreign_or_ended_calls(db, case):
    from app.services.conversation import service

    f, identity, call = await seed(db)
    member_id = identity.member_id
    if case == "other_member":
        member_id = identity.member_id + 999
    else:
        call.status = "ended"
        call.ended_at = NOW
    await db.commit()
    await service.leave_call(db, member_id=member_id, call_id=call.id)
    await db.commit()
    assert (
        await db.scalar(
            select(func.count())
            .select_from(ChattingHistory)
            .where(ChattingHistory.message_type == "call_leave")
        )
        == 0
    )


async def test_start_detects_end_accepted_during_remote_lookup_window(
    db, db_session_factory, monkeypatch
):
    """원격 조회 동안 /end 가 접수되면 재잠금 뒤 409 다 — 정산 중인 통화를 이어하기로 내주지 않는다."""

    from app.models import Character
    from app.services.character import chat_svc
    from app.services.conversation import service

    f, identity, call = await seed(db)
    (await db.get(Character, identity.character_id)).chat_enabled = True
    await db.commit()

    async def end_lands_meanwhile(chat, member_id, run_id):
        async with db_session_factory() as other:
            await f.request_call_end(
                other, member_id=identity.member_id, call_id=call.id, now=NOW
            )
            await other.commit()
        return chat_svc.liveness_of(
            {"chapter": {"status": "ACTIVE", "turnLimit": 10}, "turn": {"used": 3, "remaining": 7}}
        )

    monkeypatch.setattr(chat_svc, "run_liveness", end_lands_meanwhile)
    with pytest.raises(DomainError) as error:
        await service.start_or_resume_call(
            make_chat(),
            db, member_id=identity.member_id, character_id=identity.character_id
        )
    assert error.value.status_code == 409
    assert error.value.detail["code"] == "CALL_FINALIZATION_IN_PROGRESS"


async def test_start_returns_auto_settled_call_for_end_without_remote_lookup(
    db, monkeypatch
):
    """턴을 다 써 자동 정산된 run 의 통화(active)는 같은 통화다 — /end 만 남아 결과 화면을 본다."""
    from app.models import Character, ChatRunFinalization
    from app.services.character import chat_svc
    from app.services.conversation import service

    f, identity, call = await seed(db)
    (await db.get(Character, identity.character_id)).chat_enabled = True
    job = await db.get(ChatRunFinalization, identity.run_id)
    job.state = "succeeded"
    job.settlement = {
        "run_id": identity.run_id,
        "stage_uid": str(identity.stage_uid),
        "passed": True,
        "axes": None,
        "reason_codes": [],
        "final_dialogue": None,
        "applied_stage": 1,
    }
    room = await db.scalar(select(ChattingRoom))
    db.add(
        ChattingHistory(
            chatting_room_id=room.id,
            sender_type="user",
            message_type="text",
            content="hello",
            created_at=NOW,
            occurred_at=NOW,
        )
    )
    await db.commit()

    async def must_not_be_called(chat, member_id, run_id):
        raise AssertionError("ledger already knows the run is settled")

    monkeypatch.setattr(chat_svc, "run_liveness", must_not_be_called)
    later = await service.start_or_resume_call(
        make_chat(),
        db, member_id=identity.member_id, character_id=identity.character_id
    )
    assert later.call.id == call.id and later.resumed is True
    assert later.call.status == "active"


async def test_start_uses_local_history_for_resumed_when_chat_svc_unreachable(
    db, monkeypatch
):
    """조회 실패는 '모른다'다. resumed 는 이 통화 동안의 사용자 발화 기록으로 가른다."""
    from app.models import Character
    from app.services.character import chat_svc
    from app.services.conversation import service

    f, identity, call = await seed(db)
    (await db.get(Character, identity.character_id)).chat_enabled = True
    room = await db.scalar(select(ChattingRoom))
    db.add(
        ChattingHistory(
            chatting_room_id=room.id,
            video_chatting_id=call.id,
            sender_type="user",
            message_type="text",
            content="hello",
            created_at=NOW + timedelta(seconds=1),
            occurred_at=NOW + timedelta(seconds=1),
        )
    )
    await db.commit()
    monkeypatch.setattr(chat_svc, "run_liveness", _liveness(None))
    later = await service.start_or_resume_call(
        make_chat(),
        db, member_id=identity.member_id, character_id=identity.character_id
    )
    assert later.call.id == call.id and later.resumed is True
