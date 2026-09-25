"""Dedicated disposable PostgreSQL only; never uses application DATABASE_URL."""

import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.models import (
    CallFinalizationIntent,
    ChatRunFinalization,
    ChattingHistory,
    MemberStageSettlement,
    MemberCharacter,
)
from app.services.character.chat_svc import Settlement
from app.services.conversation import finalization as f
from app.services.conversation.finalization_types import RunIdentity
from tests.services.test_call_finalization import seed

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def pg_factory():
    url = os.getenv("FINALIZATION_TEST_DATABASE_URL")
    if not url:
        pytest.skip(
            "FINALIZATION_TEST_DATABASE_URL is required for disposable PostgreSQL concurrency tests"
        )
    schema = "finalization_" + uuid.uuid4().hex
    engine = create_async_engine(
        url, connect_args={"server_settings": {"search_path": schema}}
    )
    async with engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        async with engine.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await engine.dispose()


async def ready(factory, count=1):
    async with factory() as db:
        _, identity, call = await seed(db)
        await f.request_run(db, run_id=identity.run_id, force=True)
        for n in range(1, count):
            ident = RunIdentity(
                f"run-{n}",
                identity.member_id,
                identity.character_id,
                identity.stage_uid,
            )
            await f.register_run(db, identity=ident)
            await f.request_run(db, run_id=ident.run_id, force=True)
        await db.commit()
        return identity, call.id


async def claim(factory):
    async with factory() as db:
        result = await f.claim_due(
            db, now=datetime.now(timezone.utc) + timedelta(days=999), lease_seconds=90
        )
        await db.commit()
        return result


async def test_independent_claimants_and_skip_locked(pg_factory):
    await ready(pg_factory, 2)
    async with pg_factory() as first:
        one = await f.claim_due(first, now=datetime.now(timezone.utc), lease_seconds=90)
        two = await asyncio.wait_for(claim(pg_factory), 2)
        assert one.identity.run_id != two.identity.run_id
        await first.commit()
    assert await claim(pg_factory) is None


async def test_gone_retirement_uses_database_time_and_preserves_end_intent(pg_factory):
    identity, call_id = await ready(pg_factory)
    async with pg_factory() as db:
        await f.request_call_end(
            db, member_id=identity.member_id, call_id=call_id,
            now=datetime.now(timezone.utc),
        )
        job = await db.get(ChatRunFinalization, identity.run_id)
        db_now = await f.database_now(db)
        job.last_error_code = f"RUN_GONE_2_{int(db_now.timestamp()) - 30}"
        await db.commit()
    current = await claim(pg_factory)
    async with pg_factory() as db:
        # A worker clock years ahead must not skip the two-minute floor.
        assert await f.record_run_gone(
            db, claim=current, now=datetime(2100, 1, 1, tzinfo=timezone.utc)
        ) == "retry"
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "pending" and not job.close_without_settlement
        db_now = await f.database_now(db)
        job.last_error_code = f"RUN_GONE_3_{int(db_now.timestamp()) - 130}"
        job.available_at = db_now - timedelta(seconds=1)
        await db.commit()
    current = await claim(pg_factory)
    async with pg_factory() as db:
        # A clock years behind must not prevent confirmed absence from retiring.
        assert await f.record_run_gone(
            db, claim=current, now=datetime(2000, 1, 1, tzinfo=timezone.utc)
        ) == "run_gone"
        await db.commit()
        state = await f.read_call_state(db, call_id=call_id)
        intent = await db.get(CallFinalizationIntent, call_id)
        assert state.failure_code == "CALL_RUN_CLOSED" and state.settlement is None
        assert intent.end_requested_at is not None and intent.completed_at is None
        assert (await db.scalar(select(MemberCharacter))).stage == 0


async def test_db_clock_and_expired_lease_fencing(pg_factory):
    identity, _ = await ready(pg_factory)
    first = await claim(pg_factory)
    async with pg_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.lease_until < datetime.now(timezone.utc) + timedelta(minutes=2)
        job.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        await db.commit()
    second = await claim(pg_factory)
    assert second.lease_token != first.lease_token
    async with pg_factory() as db:
        assert (
            await f.record_retry(
                db, claim=first, error_code="OLD", now=datetime.now(timezone.utc)
            )
            == "lease_lost"
        )
        assert (
            await f.ingest_settlement(
                db,
                claim=first,
                remote=Settlement(
                    True, run_id=identity.run_id, stage_uid=identity.stage_uid
                ),
                now=datetime.now(timezone.utc),
            )
            == "lease_lost"
        )
        await db.commit()


async def test_concurrent_different_runs_accumulate_pair_once_each(pg_factory):
    await ready(pg_factory, 2)
    claims = await asyncio.gather(claim(pg_factory), claim(pg_factory))

    async def ingest(c):
        async with pg_factory() as db:
            result = await f.ingest_settlement(
                db,
                claim=c,
                remote=Settlement(
                    True,
                    affinity_score=14,
                    affinity_target=7,
                    run_id=c.identity.run_id,
                    stage_uid=c.identity.stage_uid,
                ),
                now=datetime.now(timezone.utc),
            )
            await db.commit()
            return result

    assert await asyncio.wait_for(asyncio.gather(*(ingest(c) for c in claims)), 3) == [
        "succeeded",
        "succeeded",
    ]
    async with pg_factory() as db:
        pair = await db.scalar(select(MemberCharacter))
        # 쌍 단위 affinity 컬럼은 은퇴했으므로 단계와 원장만 검증한다.
        assert pair.cleared_stage_count == 1
        assert (
            await db.scalar(select(func.count()).select_from(MemberStageSettlement))
            == 2
        )


async def test_end_and_ingestion_serialize_without_deadlock(pg_factory):
    identity, call_id = await ready(pg_factory)
    c = await claim(pg_factory)

    async def end():
        async with pg_factory() as db:
            await f.request_call_end(
                db,
                member_id=identity.member_id,
                call_id=call_id,
                now=datetime.now(timezone.utc),
            )
            await db.commit()

    async def ingest():
        async with pg_factory() as db:
            await f.ingest_settlement(
                db,
                claim=c,
                remote=Settlement(
                    True,
                    reason_codes=("OK",),
                    run_id=identity.run_id,
                    stage_uid=identity.stage_uid,
                ),
                now=datetime.now(timezone.utc),
            )
            await db.commit()

    await asyncio.wait_for(asyncio.gather(end(), ingest(), end()), 3)
    async with pg_factory() as db:
        intent = await db.get(CallFinalizationIntent, call_id)
        assert intent.completed_at is not None
        assert (await db.get(ChatRunFinalization, identity.run_id)).state == "succeeded"
        assert (
            await db.scalar(
                select(func.count())
                .select_from(ChattingHistory)
                .where(ChattingHistory.message_type == "call_end")
            )
            == 1
        )
        assert (
            await db.scalar(select(func.count()).select_from(MemberStageSettlement))
            == 1
        )


async def test_first_synchronous_send_and_start_share_pair_lock_order(
    pg_factory, monkeypatch
):
    from fastapi import HTTPException

    from app.models import Character, Member, VideoChatting
    from app.services.character_chat import service as messages
    from app.services.conversation import service as calls
    from tests.services.character_chat.test_send_message import (
        FakeChatClient,
        _planner_off,
    )

    async with pg_factory() as db:
        await db.flush()
        member = Member(nickname="owner", status="active")
        character = Character(
            name="race", handle="race", chat_enabled=True
        )
        db.add_all([member, character])
        await db.commit()
        member_id, character_id = member.id, character.id
    room_created = asyncio.Event()
    start_waiting = asyncio.Event()
    release_send = asyncio.Event()
    original_room = messages._get_or_create_room
    original_lock = f.lock_pair

    async def room(*args, **kwargs):
        result = await original_room(*args, **kwargs)
        room_created.set()
        await release_send.wait()
        return result

    async def pair_lock(*args, **kwargs):
        if asyncio.current_task().get_name() == "start-call-race":
            start_waiting.set()
        return await original_lock(*args, **kwargs)

    async def unavailable(*args, **kwargs):
        return None

    monkeypatch.setattr(messages, "_get_or_create_room", room)
    monkeypatch.setattr(f, "lock_pair", pair_lock)
    monkeypatch.setattr(messages.chat_svc, "ensure_run", unavailable)

    async def send():
        async with pg_factory() as db:
            with pytest.raises(HTTPException):
                await messages.send_message(
                    db,
                    member_id=member_id,
                    character_ref="race",
                    message="hello",
                    chat_client=FakeChatClient(),
                    planner=_planner_off(),
                )

    async def start():
        async with pg_factory() as db:
            call = await calls.start_call(
                db, member_id=member_id, character_id=character_id
            )
            await db.commit()
            return call.id

    sending = asyncio.create_task(send(), name="send-race")
    await asyncio.wait_for(room_created.wait(), 2)
    starting = asyncio.create_task(start(), name="start-call-race")
    await asyncio.wait_for(start_waiting.wait(), 2)
    release_send.set()
    await asyncio.wait_for(asyncio.gather(sending, starting), 3)
    async with pg_factory() as db:
        assert await db.scalar(select(func.count()).select_from(MemberCharacter)) == 1
        assert await db.scalar(select(func.count()).select_from(VideoChatting)) == 1


@pytest.mark.parametrize("code", ["GENERATION_PENDING", "RUN_UNAVAILABLE"])
async def test_terminal_and_retry_serialize_without_losing_new_version(pg_factory, code):
    async with pg_factory() as db:
        _, identity, _ = await seed(db)
        await f.request_run(db, run_id=identity.run_id, turn_no=1)
        await db.commit()
    claimed = await claim(pg_factory)
    async with pg_factory() as first:
        await f.lock_pair(first, identity.member_id, identity.character_id)
        await f.request_run(first, run_id=identity.run_id, turn_no=2)
        async def retry():
            async with pg_factory() as second:
                result = await f.record_retry(second, claim=claimed, error_code=code, now=datetime.now(timezone.utc))
                await second.commit()
                return result
        pending = asyncio.create_task(retry())
        await first.commit()
        await asyncio.wait_for(pending, 2)
    async with pg_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.request_version == claimed.claimed_version + 1
        assert row.failure_count == int(code != "GENERATION_PENDING")
        assert (row.available_at - row.updated_at).total_seconds() == (0 if code == "GENERATION_PENDING" else 1)
        available = row.available_at
        await f.request_run(db, run_id=identity.run_id, turn_no=2)
        assert row.available_at == available


async def test_force_promotion_during_successful_check_is_still_pending(pg_factory):
    async with pg_factory() as db:
        _, identity, call = await seed(db)
        await f.request_run(db, run_id=identity.run_id, turn_no=1)
        await db.commit()
    claimed = await claim(pg_factory)
    async with pg_factory() as first:
        await f.request_call_end(first, member_id=identity.member_id, call_id=call.id, now=datetime.now(timezone.utc))
        async def finish():
            async with pg_factory() as second:
                await f.finish_check(second, claim=claimed, now=datetime.now(timezone.utc))
                await second.commit()
        finishing = asyncio.create_task(finish())
        await first.commit()
        await asyncio.wait_for(finishing, 2)
    async with pg_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.state == "pending" and row.force_finalize
        assert row.failure_count == 0
