"""통화가 끝나면 어느 길로 끝났든 `call_end` 마커가 닫힌 시각에 하나 남는다(ADR-0003 시작·종료 짝)."""

from datetime import timedelta, timezone

import pytest
from sqlalchemy import delete, select

from app.models import ChattingHistory, ChattingRoom
from tests.services.test_call_finalization import NOW, seed

pytestmark = pytest.mark.asyncio


async def _end_markers(db, call_id):
    return list(
        await db.scalars(
            select(ChattingHistory).where(
                ChattingHistory.video_chatting_id == call_id,
                ChattingHistory.message_type == "call_end",
            )
        )
    )


async def _assert_closed_with_one_marker(db, call):
    await db.refresh(call)
    markers = await _end_markers(db, call.id)
    assert call.status == "ended" and call.ended_at is not None
    assert len(markers) == 1
    assert markers[0].occurred_at.replace(tzinfo=timezone.utc) == call.ended_at.replace(
        tzinfo=timezone.utc
    )


async def test_abandon_leaves_one_end_marker(db):
    from app.services.conversation import service

    f, identity, call = await seed(db)
    await db.commit()
    await service.abandon_call(db, member_id=identity.member_id, call_id=call.id)
    await _assert_closed_with_one_marker(db, call)
    await service.abandon_call(db, member_id=identity.member_id, call_id=call.id)
    await _assert_closed_with_one_marker(db, call)


async def test_run_gone_close_leaves_one_end_marker(db):
    from app.models import ChatRunFinalization

    f, identity, call = await seed(db)
    await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=NOW)
    claim = await f.claim_due(db, now=NOW, lease_seconds=90)
    row = await db.get(ChatRunFinalization, identity.run_id)
    row.last_error_code = f"RUN_GONE_2_{int(NOW.timestamp()) - 130}"
    await db.flush()
    await f.record_run_gone(db, claim=claim, now=NOW + timedelta(seconds=1))
    assert row.last_error_code == "RUN_GONE"
    await _assert_closed_with_one_marker(db, call)


async def test_session_rejected_after_abandon_keeps_one_end_marker(db):
    from app.services.conversation import call_session as s, service
    from tests.services.test_call_session import unbound

    _, identity, call, request = await unbound(db)
    await s.prepare_call_session_request(db, call_id=call.id, request=request)
    claim = await s.claim_due_call_session(db, now=NOW, lease_seconds=90)
    await db.commit()
    await service.abandon_call(db, member_id=identity.member_id, call_id=call.id)
    assert await s.record_call_session_rejected(
        db, claim=claim, error_code="SESSION_REJECTED", now=NOW + timedelta(seconds=1)
    )
    await _assert_closed_with_one_marker(db, call)


async def test_end_without_a_room_closes_the_call_without_a_marker(db):
    from app.models.chatting.call_finalization_intent import CallFinalizationIntent

    f, identity, call = await seed(db)
    intent = await db.get(CallFinalizationIntent, call.id)
    intent.run_id = None
    await db.execute(delete(ChattingRoom))
    await db.flush()
    state = await f.request_call_end(
        db, member_id=identity.member_id, call_id=call.id, now=NOW
    )
    assert state.completed
    assert call.status == "ended" and call.ended_at is not None
    assert await _end_markers(db, call.id) == []
