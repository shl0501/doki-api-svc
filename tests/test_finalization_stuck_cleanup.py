"""LLD-B: 멈춘 정산 정리 — 재시도 상한, 평가 불가 전환, idle 점검, 오래된 통화 정리, 운영 명령."""

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.services.character import chat_svc
from tests.services.test_call_finalization import seed
from tests.test_call_finalization_worker import snapshot as remote_body
from tests.chat_clients import make_chat

pytestmark = pytest.mark.asyncio


def _settings(monkeypatch, **values):
    settings = get_settings()
    for name, value in values.items():
        monkeypatch.setattr(settings, name, value)


def _now():
    return datetime.now(timezone.utc)


async def _claim(f, db, now):
    claim = await f.claim_due(db, now=now, lease_seconds=90)
    assert claim is not None
    return claim


def _stub_remote(monkeypatch, factory, identity, *, status, remaining=9, extra=None):
    async def read(*args, **kwargs):
        if status is None:
            return None
        body = await remote_body(factory, identity, status=status)
        body["turn"] = {"used": 10 - remaining, "remaining": remaining}
        body.update(extra or {})
        return body

    monkeypatch.setattr(chat_svc, "_run_body", read)


# ── B-4 재시도 상한 ─────────────────────────────────────────────────────────


async def test_failure_cap_is_off_by_default(db):
    from app.models import ChatRunFinalization

    f, identity, _ = await seed(db)
    await f.request_run(db, run_id=identity.run_id, force=True)
    row = await db.get(ChatRunFinalization, identity.run_id)
    row.failure_count = 500
    now = _now() + timedelta(seconds=1)
    claim = await _claim(f, db, now)
    assert await f.record_retry(db, claim=claim, error_code="SETTLEMENT_UNAVAILABLE", now=now) == "retry"
    assert row.first_failed_at is None and row.closed_reason is None
    assert not row.close_without_settlement and f._utc(row.available_at) > now


async def test_failure_cap_closes_without_settlement_once(db, monkeypatch):
    from app.models import ChatRunFinalization

    _settings(monkeypatch, finalization_failure_cap_enabled=True, finalization_failure_cap=3)
    f, identity, _ = await seed(db)
    await f.request_run(db, run_id=identity.run_id, force=True)
    row = await db.get(ChatRunFinalization, identity.run_id)
    now = _now() + timedelta(seconds=1)
    first = now
    for _ in range(2):
        claim = await _claim(f, db, now)
        assert await f.record_retry(db, claim=claim, error_code="SETTLEMENT_UNAVAILABLE", now=now) == "retry"
        now = f._utc(row.available_at) + timedelta(seconds=1)
    assert f._utc(row.first_failed_at) == first
    claim = await _claim(f, db, now)
    assert await f.record_retry(db, claim=claim, error_code="SETTLEMENT_UNAVAILABLE", now=now) == "closed_by_cap"
    assert row.close_without_settlement and row.closed_reason == "FAILURE_CAP"
    assert row.state == "pending" and f._utc(row.available_at) == now and row.lease_token is None
    # 이미 까닭을 얻은 행은 다시 세지 않고 보통의 백오프로 돈다.
    claim = await _claim(f, db, now)
    assert claim.close_without_settlement
    assert await f.record_retry(db, claim=claim, error_code="CLOSE_UNAVAILABLE", now=now) == "retry"
    assert f._utc(row.available_at) > now


async def test_failure_cap_window_and_success_reset(db, monkeypatch):
    from app.models import ChatRunFinalization

    _settings(monkeypatch, finalization_failure_cap_enabled=True, finalization_failure_window_seconds=3600)
    f, identity, _ = await seed(db)
    await f.request_run(db, run_id=identity.run_id, force=True)
    row = await db.get(ChatRunFinalization, identity.run_id)
    now = _now() + timedelta(seconds=1)
    claim = await _claim(f, db, now)
    assert await f.record_retry(db, claim=claim, error_code="SETTLEMENT_UNAVAILABLE", now=now) == "retry"
    assert row.cap_failure_count == 1
    # 진행 확인이 끝나면 상한 계수와 실패 시작 시각을 비운다.
    now = f._utc(row.available_at) + timedelta(seconds=1)
    claim = await _claim(f, db, now)
    await f.finish_check(db, claim=claim, now=now)
    assert row.first_failed_at is None and row.failure_count == 0 and row.cap_failure_count == 0
    # 기간이 지나면 횟수가 적어도 닫는다.
    claim = await _claim(f, db, now)
    assert await f.record_retry(db, claim=claim, error_code="SETTLEMENT_UNAVAILABLE", now=now) == "retry"
    later = now + timedelta(hours=2)
    claim = await _claim(f, db, later)
    assert await f.record_retry(db, claim=claim, error_code="SETTLEMENT_UNAVAILABLE", now=later) == "closed_by_cap"
    assert row.failure_count == 2 and row.cap_failure_count == 2


TRANSPORT_CODES = ("RUN_UNAVAILABLE", "ATTEMPT_FAILED", "ATTEMPT_TIMEOUT", "CLOSE_UNAVAILABLE")


async def _fail(f, db, row, code, now):
    claim = await _claim(f, db, now)
    outcome = await f.record_retry(db, claim=claim, error_code=code, now=now)
    return outcome, f._utc(row.available_at) + timedelta(seconds=1)


async def _capped_run(db, monkeypatch):
    from app.models import ChatRunFinalization

    _settings(monkeypatch, finalization_failure_cap_enabled=True)
    assert get_settings().finalization_failure_cap == 60
    f, identity, _ = await seed(db)
    await f.request_run(db, run_id=identity.run_id, force=True)
    return f, await db.get(ChatRunFinalization, identity.run_id)


async def test_chat_outage_transport_failures_never_close_by_cap(db, monkeypatch):
    f, row = await _capped_run(db, monkeypatch)
    now = _now() + timedelta(seconds=1)
    for index in range(100):
        outcome, now = await _fail(f, db, row, TRANSPORT_CODES[index % len(TRANSPORT_CODES)], now)
        assert outcome == "retry"
    # 장애가 상한 기간(6시간)을 넘겨 이어져도 전송 실패만으로는 닫히지 않는다.
    outcome, _ = await _fail(f, db, row, "RUN_UNAVAILABLE", now + timedelta(hours=7))
    assert outcome == "retry"
    assert row.failure_count == 101 and row.cap_failure_count == 0 and row.first_failed_at is None
    assert not row.close_without_settlement and row.closed_reason is None
    # 백오프는 예전처럼 failure_count 로 늘어 최대치에 머문다.
    assert row.last_error_code == "RUN_UNAVAILABLE"


async def test_sixty_settlement_unavailable_failures_close_by_cap(db, monkeypatch):
    f, row = await _capped_run(db, monkeypatch)
    now = _now() + timedelta(seconds=1)
    for _ in range(59):
        outcome, now = await _fail(f, db, row, "SETTLEMENT_UNAVAILABLE", now)
        assert outcome == "retry"
    assert row.cap_failure_count == 59 and not row.close_without_settlement
    outcome, _ = await _fail(f, db, row, "SETTLEMENT_UNAVAILABLE", now)
    assert outcome == "closed_by_cap"
    assert row.cap_failure_count == 60 and row.closed_reason == "FAILURE_CAP"
    assert row.close_without_settlement and row.state == "pending"


async def test_mixed_failures_count_only_settlement_unavailable(db, monkeypatch):
    f, row = await _capped_run(db, monkeypatch)
    now = _now() + timedelta(seconds=1)
    # 전송 실패가 먼저 와도 계수와 기간의 시작점이 되지 않는다.
    for code in TRANSPORT_CODES:
        outcome, now = await _fail(f, db, row, code, now)
        assert outcome == "retry"
    assert row.first_failed_at is None
    first_counted = now
    for index in range(59):
        outcome, now = await _fail(f, db, row, "SETTLEMENT_UNAVAILABLE", now)
        assert outcome == "retry"
        outcome, now = await _fail(f, db, row, TRANSPORT_CODES[index % len(TRANSPORT_CODES)], now)
        assert outcome == "retry"
    assert f._utc(row.first_failed_at) == first_counted
    assert row.cap_failure_count == 59 and row.failure_count == 4 + 59 * 2
    # 계수 대상이 아닌 실패는 상한(60)에 닿지 않는다. 다음 계수 실패에서만 닫힌다.
    outcome, now = await _fail(f, db, row, "ATTEMPT_TIMEOUT", now)
    assert outcome == "retry" and not row.close_without_settlement
    outcome, _ = await _fail(f, db, row, "SETTLEMENT_UNAVAILABLE", now)
    assert outcome == "closed_by_cap" and row.cap_failure_count == 60


async def test_window_starts_at_first_counted_failure_and_is_judged_on_counted_codes(db, monkeypatch):
    f, row = await _capped_run(db, monkeypatch)
    now = _now() + timedelta(seconds=1)
    outcome, now = await _fail(f, db, row, "SETTLEMENT_UNAVAILABLE", now)
    assert outcome == "retry"
    # 기간이 지나도 전송 실패로는 판정하지 않는다.
    later = now + timedelta(hours=7)
    outcome, later = await _fail(f, db, row, "RUN_UNAVAILABLE", later)
    assert outcome == "retry" and not row.close_without_settlement
    outcome, _ = await _fail(f, db, row, "SETTLEMENT_UNAVAILABLE", later)
    assert outcome == "closed_by_cap" and row.cap_failure_count == 2


async def test_generation_pending_wait_never_counts_toward_cap(db, monkeypatch):
    from app.models import ChatRunFinalization

    _settings(monkeypatch, finalization_failure_cap_enabled=True, finalization_failure_cap=1)
    f, identity, _ = await seed(db)
    await f.request_run(db, run_id=identity.run_id, force=True)
    now = _now() + timedelta(seconds=1)
    claim = await _claim(f, db, now)
    assert await f.record_retry(db, claim=claim, error_code="GENERATION_PENDING", now=now) == "deferred"
    row = await db.get(ChatRunFinalization, identity.run_id)
    assert row.first_failed_at is None and not row.close_without_settlement


# ── 까닭이 남은 정산 없는 종료의 마무리 ─────────────────────────────────────


async def test_reasoned_close_ends_open_call_like_abandon_without_touching_billing(db):
    from app.models import CallFinalizationIntent, ChatRunFinalization

    f, identity, call = await seed(db)
    until = _now() - timedelta(minutes=5)
    call.billed_minutes, call.billed_until = 4, until
    assert await f.request_unjudged_close(db, run_id=identity.run_id, reason="FAILURE_CAP")
    now = _now() + timedelta(seconds=1)
    claim = await _claim(f, db, now)
    assert await f.finish_abandoned(db, claim=claim, now=now) == "not_exhausted"
    row = await db.get(ChatRunFinalization, identity.run_id)
    intent = await db.get(CallFinalizationIntent, call.id)
    assert row.state == "idle" and row.close_without_settlement and row.closed_reason == "FAILURE_CAP"
    assert call.status == "ended" and intent.end_reason == "ABANDONED_REENTRY"
    assert call.mission_cleared is None
    assert call.billed_minutes == 4 and f._utc(call.billed_until) == until


async def test_reasoned_close_completes_a_pending_user_end_without_result(db):
    from app.models import CallFinalizationIntent, ChatRunFinalization

    f, identity, call = await seed(db)
    state = await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=_now())
    assert not state.completed
    assert await f.request_unjudged_close(db, run_id=identity.run_id, reason="ASSESSMENT_BLOCKED")
    now = _now() + timedelta(seconds=1)
    claim = await _claim(f, db, now)
    assert await f.finish_abandoned(db, claim=claim, now=now) == "succeeded"
    row = await db.get(ChatRunFinalization, identity.run_id)
    intent = await db.get(CallFinalizationIntent, call.id)
    assert row.state == "succeeded" and row.settlement is None and row.close_without_settlement
    assert intent.completed_at is not None and call.status == "ended" and call.mission_cleared is None
    again = await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=_now())
    assert again.completed and again.settlement is None


async def test_unreasoned_close_after_user_end_keeps_existing_retry(db):
    from app.models import ChatRunFinalization

    f, identity, call = await seed(db)
    await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=_now())
    await f.request_exact_run_cleanup(db, run_id=identity.run_id)
    now = _now() + timedelta(seconds=1)
    claim = await _claim(f, db, now)
    assert await f.finish_abandoned(db, claim=claim, now=now) == "retry"
    row = await db.get(ChatRunFinalization, identity.run_id)
    assert row.last_error_code == "ABANDONED_AFTER_EXPLICIT_END" and call.status == "active"


# ── B-3 평가 불가 실행의 전환 ───────────────────────────────────────────────


@pytest.mark.parametrize("reason", [None, "ASSESSMENT_BLOCKED"])
async def test_lifecycle_abandoned_close_closes_open_call_only_with_reason(db, reason):
    from app.models import CallFinalizationIntent, ChatRunFinalization
    from app.services.conversation import finalization_lifecycle as lifecycle
    from tests.test_call_lifecycle_commands import prepared_abandoned_close

    identity, call, event = await prepared_abandoned_close(db)
    row = await db.get(ChatRunFinalization, identity.run_id)
    row.closed_reason = reason
    await db.commit()
    now = datetime(2035, 1, 1, 0, 0, 5, tzinfo=timezone.utc)
    claim, applied = await lifecycle.claim_completion(db, event=event, now=now, lease_seconds=90)
    assert claim is not None and not applied
    assert await lifecycle.apply_completion(db, claim=claim, event=event, now=now) == "succeeded"
    intent = await db.get(CallFinalizationIntent, call.id)
    assert row.state == "succeeded" and row.close_without_settlement
    if reason:
        assert call.status == "ended" and intent.end_reason == "ABANDONED_REENTRY"
    else:
        assert call.status == "active" and intent.end_reason is None


@pytest.mark.parametrize(
    ("enabled", "extra", "switched"),
    [
        (True, {"assessment": {"blocked": True, "blockedSince": "2035-01-01T00:00:00Z"}}, True),
        (True, {}, False),  # chat-svc 가 아직 필드를 내지 않는다 — 예전 동작.
        (True, {"assessment": {"blocked": False}}, False),
        (True, {"assessment": {"blocked": "true"}}, False),
        (False, {"assessment": {"blocked": True}}, False),
    ],
)
async def test_failed_finalize_switches_to_unjudged_close_only_when_blocked(
    db_session_factory, monkeypatch, enabled, extra, switched
):
    from app.models import ChatRunFinalization
    from app.services.conversation import finalization_worker as w

    _settings(monkeypatch, finalization_blocked_close_enabled=enabled)
    async with db_session_factory() as db:
        f, identity, _ = await seed(db)
        await f.request_run(db, run_id=identity.run_id, force=True)
        await db.commit()

    async def finalize(*args):
        return None  # FINAL_BARRIER_TIMEOUT 503 은 여기서 None 이 된다.

    monkeypatch.setattr(chat_svc, "finalize_run", finalize)
    _stub_remote(monkeypatch, db_session_factory, identity, status="RESOLVING", remaining=0, extra=extra)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        if switched:
            assert job.close_without_settlement and job.closed_reason == "ASSESSMENT_BLOCKED"
            assert job.state == "pending" and job.last_error_code is None and job.failure_count == 0
        else:
            assert not job.close_without_settlement and job.closed_reason is None
            assert job.last_error_code == "SETTLEMENT_UNAVAILABLE"


async def test_blocked_run_is_abandoned_remotely_and_its_call_closed(db_session_factory, monkeypatch):
    from app.models import CallFinalizationIntent, ChatRunFinalization, VideoChatting
    from app.services.conversation import finalization_worker as w

    _settings(monkeypatch, finalization_blocked_close_enabled=True)
    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_run(db, run_id=identity.run_id, force=True)
        await db.commit()
        call_id = call.id
    closed = []

    async def finalize(*args):
        return None

    async def read(*args, **kwargs):
        body = await remote_body(db_session_factory, identity, status="ABANDONED" if closed else "RESOLVING")
        body["turn"] = {"used": 10, "remaining": 0}
        body["assessment"] = {"blocked": True}
        return body

    async def close(chat, member_id, run_id):
        closed.append(run_id)
        return True

    monkeypatch.setattr(chat_svc, "finalize_run", finalize)
    monkeypatch.setattr(chat_svc, "_run_body", read)
    monkeypatch.setattr(chat_svc, "close_run_on_exit", close)
    assert await w.run_one_due(make_chat(), db_session_factory)
    assert await w.run_one_due(make_chat(), db_session_factory)
    assert closed == [identity.run_id]
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "idle" and job.close_without_settlement and job.settlement is None
        assert job.last_error_code == "RUN_CLOSED_WITHOUT_SETTLEMENT"
        assert (await db.get(VideoChatting, call_id)).status == "ended"
        assert (await db.get(CallFinalizationIntent, call_id)).end_reason == "ABANDONED_REENTRY"
    assert not await w.run_one_due(make_chat(), db_session_factory)


# ── B-5 idle 원장 점검 ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("status", "remaining", "action"),
    [
        ("RESOLVING", 0, "finalize"),
        ("ACTIVE", 0, "finalize"),
        ("ABANDONED", 9, "reconcile"),
        ("COMPLETED", 0, "reconcile"),
        ("ACTIVE", 3, "touch"),
        (None, 0, "skip_unreadable"),
    ],
)
async def test_idle_sweep_rescues_by_remote_state(db_session_factory, monkeypatch, status, remaining, action):
    from app.models import ChatRunFinalization
    from app.services.conversation.finalization_idle_sweep import sweep_idle

    stale = _now() - timedelta(hours=1)
    async with db_session_factory() as db:
        f, identity, _ = await seed(db)
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "idle"
        job.updated_at = stale
        await db.commit()
    _stub_remote(monkeypatch, db_session_factory, identity, status=status, remaining=remaining)
    results = await sweep_idle(make_chat(), db_session_factory)
    assert [(item.run_id, item.action) for item in results] == [(identity.run_id, action)]
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        if action == "finalize":
            assert job.state == "pending" and job.force_finalize and not job.close_without_settlement
        elif action == "reconcile":
            assert job.state == "pending" and job.close_without_settlement and job.closed_reason is None
        elif action == "touch":
            assert job.state == "idle" and f._utc(job.updated_at) > stale
        else:
            assert job.state == "idle" and f._utc(job.updated_at) == stale


async def test_idle_sweep_ignores_recent_and_closed_rows(db_session_factory, monkeypatch):
    from app.models import ChatRunFinalization
    from app.services.conversation.finalization_idle_sweep import sweep_idle

    async with db_session_factory() as db:
        f, identity, _ = await seed(db)
        await db.commit()
    _stub_remote(monkeypatch, db_session_factory, identity, status="RESOLVING", remaining=0)
    assert await sweep_idle(make_chat(), db_session_factory) == []
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        job.updated_at = _now() - timedelta(hours=1)
        job.close_without_settlement = True
        await db.commit()
    assert await sweep_idle(make_chat(), db_session_factory) == []


# ── B-6 오래된 통화 정리 ───────────────────────────────────────────────────


async def _stale_call(factory, *, minutes=120):
    from app.models import Character

    async with factory() as db:
        f, identity, call = await seed(db)
        (await db.get(Character, identity.character_id)).chat_enabled = True
        call.started_at = _now() - timedelta(minutes=minutes)
        call.billed_minutes = 7
        call.billed_until = _now() - timedelta(minutes=minutes - 7)
        await db.commit()
        return f, identity, call.id, call.billed_until


async def test_stale_call_with_live_run_is_abandoned_and_billing_kept(db_session_factory, monkeypatch):
    from app.models import CallFinalizationIntent, ChatRunFinalization, VideoChatting
    from app.services.conversation.stale_call_sweep import sweep_stale_calls

    f, identity, call_id, until = await _stale_call(db_session_factory)
    _stub_remote(monkeypatch, db_session_factory, identity, status="ACTIVE", remaining=4)
    results = await sweep_stale_calls(make_chat(), db_session_factory)
    assert [(item.call_id, item.action) for item in results] == [(call_id, "abandon")]
    async with db_session_factory() as db:
        call = await db.get(VideoChatting, call_id)
        assert call.status == "ended" and call.ended_at is not None
        assert call.billed_minutes == 7 and f._utc(call.billed_until) == f._utc(until)
        assert (await db.get(CallFinalizationIntent, call_id)).end_reason == "ABANDONED_REENTRY"
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.close_without_settlement and job.state == "pending"


async def test_stale_call_with_exhausted_run_requests_settlement_first(db_session_factory, monkeypatch):
    from app.models import ChatRunFinalization, VideoChatting
    from app.services.conversation.stale_call_sweep import sweep_stale_calls

    f, identity, call_id, _ = await _stale_call(db_session_factory)
    _stub_remote(monkeypatch, db_session_factory, identity, status="RESOLVING", remaining=0)
    results = await sweep_stale_calls(make_chat(), db_session_factory)
    assert [item.action for item in results] == ["finalize"]
    async with db_session_factory() as db:
        assert (await db.get(VideoChatting, call_id)).status == "active"
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.force_finalize and job.state == "pending" and not job.close_without_settlement
    # 정산이 끝난 뒤의 점검은 원격을 읽지 않고 통화만 닫는다. 저장된 정산은 남는다.
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        job.state, job.settlement = "succeeded", {"passed": True}
        await db.commit()

    async def unexpected(*args, **kwargs):
        pytest.fail("a settled run needs no remote read")

    monkeypatch.setattr(chat_svc, "_run_body", unexpected)
    assert [item.action for item in await sweep_stale_calls(make_chat(), db_session_factory)] == ["abandon"]
    async with db_session_factory() as db:
        assert (await db.get(VideoChatting, call_id)).status == "ended"
        assert (await db.get(ChatRunFinalization, identity.run_id)).settlement == {"passed": True}


async def test_stale_call_sweep_skips_recent_unreadable_and_ending_calls(db_session_factory, monkeypatch):
    from app.models import VideoChatting
    from app.services.conversation.stale_call_sweep import sweep_stale_calls

    f, identity, call_id, _ = await _stale_call(db_session_factory, minutes=10)
    _stub_remote(monkeypatch, db_session_factory, identity, status="ACTIVE")
    assert await sweep_stale_calls(make_chat(), db_session_factory) == []
    async with db_session_factory() as db:
        call = await db.get(VideoChatting, call_id)
        call.started_at = _now() - timedelta(hours=3)
        call.billed_until = None
        await db.commit()
    _stub_remote(monkeypatch, db_session_factory, identity, status=None)
    assert [item.action for item in await sweep_stale_calls(make_chat(), db_session_factory)] == ["skip_unreadable"]
    async with db_session_factory() as db:
        await f.request_call_end(db, member_id=identity.member_id, call_id=call_id, now=_now())
        await db.commit()
    assert [item.action for item in await sweep_stale_calls(make_chat(), db_session_factory)] == ["skip_end_in_progress"]
    async with db_session_factory() as db:
        assert (await db.get(VideoChatting, call_id)).status == "active"


async def test_stale_call_sweep_skips_a_call_with_a_recent_turn(db_session_factory, monkeypatch):
    from app.models.chatting.chatting_room import ChattingRoom
    from app.services.chat_stream.ledger import ChatStreamLedger
    from app.services.conversation.stale_call_sweep import sweep_stale_calls

    f, identity, call_id, _ = await _stale_call(db_session_factory)
    async with db_session_factory() as db:
        room_id = await db.scalar(select(ChattingRoom.id))
        await ChatStreamLedger.admit(db, member_id=identity.member_id, character_id=identity.character_id,
                                     chatting_room_id=room_id, client_message_id="recent", user_message="hi")
        await db.commit()
    _stub_remote(monkeypatch, db_session_factory, identity, status="ACTIVE")
    assert await sweep_stale_calls(make_chat(), db_session_factory) == []


# ── B-1 운영 명령 ──────────────────────────────────────────────────────────


async def test_ops_finalize_dry_run_rolls_back_and_apply_commits(db_session_factory):
    from app.models import ChatRunFinalization
    from app.ops import finalization_ops as ops

    async with db_session_factory() as db:
        f, identity, _ = await seed(db)
        await db.commit()
    dry = await ops.finalize(db_session_factory, run_id=identity.run_id, actor="ops", reason="LLD-B", apply=False)
    assert dry["before"]["run"]["state"] == "idle"
    assert dry["after"]["run"]["state"] == "pending" and dry["after"]["run"]["force_finalize"]
    assert any("통화는 열린 채" in note for note in dry["notes"])
    json.dumps(dry, default=str)
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "idle" and not job.force_finalize
    applied = await ops.finalize(db_session_factory, run_id=identity.run_id, actor="ops", reason="LLD-B", apply=True)
    assert applied["applied"]
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "pending" and job.force_finalize


async def test_ops_close_open_call_uses_abandon_call(db_session_factory, monkeypatch):
    from app.models import ChatRunFinalization, VideoChatting
    from app.ops import finalization_ops as ops

    f, identity, call_id, until = await _stale_call(db_session_factory)
    _stub_remote(monkeypatch, db_session_factory, identity, status="RESOLVING", remaining=0,
                 extra={"assessment": {"blocked": True}})
    dry = await ops.close_without_settlement(
        make_chat(),
        db_session_factory, run_id=identity.run_id, actor="ops", reason="run_b237", apply=False
    )
    assert dry["path"] == "abandon_call" and dry["remote"]["assessment_blocked"] is True
    assert dry["after"]["call"]["status"] == "ended"
    assert dry["after"]["run"]["close_without_settlement"] and dry["after"]["run"]["closed_reason"] == "OPS_CLOSE"
    async with db_session_factory() as db:
        assert (await db.get(VideoChatting, call_id)).status == "active"
        assert not (await db.get(ChatRunFinalization, identity.run_id)).close_without_settlement
    await ops.close_without_settlement(
        make_chat(),
        db_session_factory, run_id=identity.run_id, actor="ops", reason="run_b237", apply=True
    )
    async with db_session_factory() as db:
        call = await db.get(VideoChatting, call_id)
        assert call.status == "ended" and call.billed_minutes == 7 and f._utc(call.billed_until) == f._utc(until)
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.closed_reason == "OPS_CLOSE" and job.state == "pending"


async def test_ops_close_with_pending_user_end_marks_the_ledger(db_session_factory, monkeypatch):
    from app.models import ChatRunFinalization
    from app.ops import finalization_ops as ops

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=_now())
        await db.commit()
    _stub_remote(monkeypatch, db_session_factory, identity, status="RESOLVING", remaining=0)
    result = await ops.close_without_settlement(
        make_chat(),
        db_session_factory, run_id=identity.run_id, actor="ops", reason="LLD-B", apply=True
    )
    assert result["path"] == "ledger" and result["after"]["call"]["status"] == "active"
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.close_without_settlement and job.closed_reason == "OPS_CLOSE" and job.state == "pending"


async def test_ops_close_refuses_a_prepared_lifecycle_finalize(db_session_factory, monkeypatch):
    from app.models import ChatRunFinalization
    from app.ops import finalization_ops as ops

    async with db_session_factory() as db:
        f, identity, _ = await seed(db)
        job = await db.get(ChatRunFinalization, identity.run_id)
        job.lifecycle_operation_id, job.lifecycle_command_kind = "op-1", "FINALIZE"
        await db.commit()
    _stub_remote(monkeypatch, db_session_factory, identity, status="RESOLVING", remaining=0)
    with pytest.raises(ops.OpsRefused) as refused:
        await ops.close_without_settlement(
            make_chat(),
            db_session_factory, run_id=identity.run_id, actor="ops", reason="LLD-B", apply=True
        )
    assert refused.value.code == "LIFECYCLE_FINALIZE_PENDING"
    async with db_session_factory() as db:
        assert not (await db.get(ChatRunFinalization, identity.run_id)).close_without_settlement


async def test_ops_inspect_and_dry_run_sweeps(db_session_factory, monkeypatch):
    from app.models import VideoChatting
    from app.ops import finalization_ops as ops

    f, identity, call_id, _ = await _stale_call(db_session_factory)
    _stub_remote(monkeypatch, db_session_factory, identity, status="ACTIVE", remaining=2)
    report = await ops.inspect(make_chat(), db_session_factory, [identity.run_id, "run-missing"])
    first, missing = report["runs"]
    assert first["local"]["run"]["state"] == "idle" and first["local"]["call"]["status"] == "active"
    assert first["remote"]["status"] == "ACTIVE" and first["remote"]["assessment_blocked"] is None
    assert missing["local"]["run"] is None and missing["remote"] is None
    stale = await ops.sweep_stale_calls(make_chat(), db_session_factory, actor="ops", reason="LLD-B", apply=False,
                                        limit=200, idle_minutes=30)
    assert [row["action"] for row in stale["results"]] == ["abandon"]
    async with db_session_factory() as db:
        assert (await db.get(VideoChatting, call_id)).status == "active"
    idle = await ops.sweep_idle(make_chat(), db_session_factory, actor="ops", reason="LLD-B", apply=False, limit=50)
    assert idle["results"] == []


async def test_ops_parser_defaults_to_dry_run():
    from app.ops.finalization_ops import build_parser

    args = build_parser().parse_args(
        ["close-without-settlement", "--run-id", "r", "--actor", "a", "--reason", "x"]
    )
    assert args.apply is False
    args = build_parser().parse_args(["inspect", "--run-id", "r1", "--run-id", "r2"])
    assert args.run_id == ["r1", "r2"]


@pytest.mark.parametrize("enabled", [False, True])
async def test_control_worker_starts_sweeps_only_when_enabled(db_session_factory, monkeypatch, enabled):
    import asyncio

    from app.services.conversation import finalization_idle_sweep, stale_call_sweep
    from app.services.conversation.finalization_worker import FinalizationWorker

    _settings(monkeypatch, finalization_idle_sweep_enabled=enabled, stale_call_sweep_enabled=enabled)
    started = []

    def recorder(name):
        async def loop(chat, session_factory, *, interval_seconds):
            started.append((name, interval_seconds))
            await asyncio.Event().wait()
        return loop

    monkeypatch.setattr(finalization_idle_sweep, "run_idle_sweeps", recorder("idle"))
    monkeypatch.setattr(stale_call_sweep, "run_stale_call_sweeps", recorder("stale"))
    worker = FinalizationWorker(db_session_factory, make_chat(), poll_seconds=0.01)
    worker.start()
    try:
        await asyncio.sleep(0.1)
    finally:
        await worker.stop()
    assert sorted(started) == ([("idle", 600.0), ("stale", 300.0)] if enabled else [])
