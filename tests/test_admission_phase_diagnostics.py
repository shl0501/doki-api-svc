"""Contract tests for the admission phase sink: one terminal record per span."""
import asyncio
import builtins
import json

import pytest
import sqlalchemy as sa
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


@pytest.fixture
def sink():
    from app.services.common import admission_phases

    admission_phases.reset()
    yield admission_phases
    admission_phases.reset()


def closes(records, phase):
    return [
        row
        for row in records
        if row["event"] == "admission_phase" and row["phase"] == phase
    ]


def test_success_records_one_open_and_one_terminal(sink):
    with sink.correlation("fixture-turn", attempt=1):
        with sink.phase("context"):
            pass
    records = sink.snapshot()["records"]
    assert [row["event"] for row in records] == [
        "admission_phase_open",
        "admission_phase",
    ]
    terminal = records[1]
    assert terminal["schema_version"] == 1
    assert (terminal["role"], terminal["phase"]) == ("api", "context")
    assert (terminal["correlation_id"], terminal["attempt"]) == ("fixture-turn", 1)
    assert terminal["outcome"] == "ok"
    assert terminal["ended_ns"] >= terminal["started_ns"] == records[0]["started_ns"]


@pytest.mark.parametrize(
    "error, outcome",
    [
        (RuntimeError("boom"), "error"),
        (TimeoutError(), "timeout"),
        (HTTPException(status_code=503), "rejected"),
        (asyncio.CancelledError(), "cancelled"),
    ],
)
def test_every_exit_path_records_exactly_one_terminal(sink, error, outcome):
    with sink.correlation("fixture-turn"):
        with pytest.raises(type(error)):
            with sink.phase("admission_tx"):
                raise error
    terminals = closes(sink.snapshot()["records"], "admission_tx")
    assert len(terminals) == 1
    assert terminals[0]["outcome"] == outcome


async def test_cancelled_await_inside_a_phase_still_closes_once(sink):
    started = asyncio.Event()

    async def work():
        with sink.correlation("fixture-turn"):
            with sink.phase("upstream_headers"):
                started.set()
                await asyncio.Event().wait()

    task = asyncio.create_task(work())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    terminals = closes(sink.snapshot()["records"], "upstream_headers")
    assert len(terminals) == 1 and terminals[0]["outcome"] == "cancelled"


def test_unknown_phase_is_rejected(sink):
    with pytest.raises(ValueError):
        with sink.phase("not_a_phase"):
            pass
    assert sink.snapshot()["records"] == []


def test_link_joins_request_correlation_without_inventing_ids(sink):
    with sink.correlation("request-1"):
        sink.link(turn_id="turn-9")
        sink.rebind(attempt=2)
        sink.link(turn_id="turn-9", generation_job_id="job-3", attempt=2)
        with sink.phase("accepted_commit"):
            pass
    records = sink.snapshot()["records"]
    links = [row for row in records if row["event"] == "admission_link"]
    assert [row["correlation_id"] for row in links] == ["request-1", "request-1"]
    assert (links[0]["turn_id"], links[0]["generation_job_id"]) == ("turn-9", None)
    assert (links[1]["generation_job_id"], links[1]["attempt"]) == ("job-3", 2)
    assert closes(records, "accepted_commit")[0]["attempt"] == 2


def test_unbound_records_are_labelled_instead_of_borrowing_an_id(sink):
    with sink.phase("context"):
        pass
    assert closes(sink.snapshot()["records"], "context")[0]["correlation_id"] == "unbound"


def test_full_ring_counts_drops_instead_of_silently_losing_samples(sink, monkeypatch):
    monkeypatch.setattr(sink, "_CAPACITY", 4)
    monkeypatch.setattr(sink, "_records", type(sink._records)(maxlen=4))
    with sink.correlation("fixture-turn"):
        for _ in range(3):
            with sink.phase("context"):
                pass
    snapshot = sink.snapshot()
    assert snapshot["buffered"] == 4
    assert snapshot["dropped"] == 2
    assert sink.dropped() == 2


def test_request_path_never_writes_to_disk(sink, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("admission spans must not touch the filesystem")

    monkeypatch.setattr(builtins, "open", refuse)
    with sink.correlation("fixture-turn"):
        with sink.phase("context"):
            pass
        sink.link(turn_id="turn-9")


def test_shutdown_drain_writes_once_and_empties_the_buffer(sink, tmp_path, monkeypatch):
    destination = tmp_path / "phases" / "admission.jsonl"
    with sink.correlation("fixture-turn"):
        with sink.phase("context"):
            pass
    monkeypatch.setenv("ADMISSION_PHASE_LOG", str(destination))
    assert sink.drain_on_shutdown() == 2
    assert sink.snapshot()["records"] == []
    rows = [json.loads(line) for line in destination.read_text().splitlines()]
    assert [row["event"] for row in rows] == [
        "admission_phase_open",
        "admission_phase",
        "admission_phase_drain",
    ]
    assert rows[-1]["dropped"] == 0
    assert sink.drain_on_shutdown() == 0


def test_shutdown_without_a_destination_keeps_the_buffer(sink, monkeypatch):
    monkeypatch.delenv("ADMISSION_PHASE_LOG", raising=False)
    with sink.correlation("fixture-turn"):
        with sink.phase("context"):
            pass
    assert sink.drain_on_shutdown() is None
    assert len(sink.snapshot()["records"]) == 2


async def test_db_session_separates_pool_wait_from_connection_hold(sink):
    engine = create_async_engine("sqlite+aiosqlite://")
    sink.install(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        with sink.correlation("fixture-turn", attempt=1):
            async with sink.db_session(factory(), phase_name="probe") as db:
                await db.execute(sa.text("select 1"))
                await db.commit()
    finally:
        await engine.dispose()
    row = [
        record
        for record in sink.snapshot()["records"]
        if record["event"] == "admission_db_session"
    ][0]
    assert row["phase"] == "probe" and row["outcome"] == "ok"
    assert row["started_ns"] <= row["acquired_ns"] <= row["released_ns"] <= row["ended_ns"]
    assert row["commits"] == 1 and row["rollbacks"] == 0


async def test_db_session_records_failures_without_claiming_a_connection(sink):
    engine = create_async_engine("sqlite+aiosqlite://")
    sink.install(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        with pytest.raises(HTTPException):
            async with sink.db_session(factory(), phase_name="probe"):
                raise HTTPException(status_code=409)
    finally:
        await engine.dispose()
    row = [
        record
        for record in sink.snapshot()["records"]
        if record["event"] == "admission_db_session"
    ][0]
    assert row["outcome"] == "rejected"
    assert row["acquired_ns"] is None and row["released_ns"] is None


async def test_admission_route_helpers_emit_their_phases(sink, monkeypatch):
    from app.api.routes import conversation_stream as routes

    async def fake_resolve(db, **kwargs):
        return "context-object"

    engine = create_async_engine("sqlite+aiosqlite://")
    sink.install(engine)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(routes, "AsyncSessionLocal", factory)
    monkeypatch.setattr(routes, "resolve_stream_context", fake_resolve)
    monkeypatch.setattr(routes.finalization, "begin_write", lambda db: asyncio.sleep(0))
    try:
        sink.bind("request-1")
        assert await routes._resolve_context(member_id=1, character_ref="c") == (
            "context-object"
        )
    finally:
        await engine.dispose()
    records = sink.snapshot()["records"]
    assert closes(records, "context")[0]["correlation_id"] == "request-1"
    assert [row["phase"] for row in records if row["event"] == "admission_db_session"] == [
        "resolve_context"
    ]
