"""chat-svc outbox 워커 → `POST /internal/chat-stream/turns/terminal` 계약."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import app.models  # noqa: F401 — Base.metadata.create_all 이 모든 테이블을 보게 한다.
from app.api.routes import internal_chat_stream
from app.config import get_settings
from app.db.base import Base
from app.main import create_app
from app.models.character.character import Character
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.media.voice import Voice
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    StreamOperationKind,
    StreamTurnStatus,
)

TOKEN = "internal-secret"
PATH = "/internal/chat-stream/turns/terminal"


@pytest.fixture
def internal_token(monkeypatch):
    monkeypatch.setattr(get_settings(), "chat_svc_internal_token", TOKEN, raising=False)
    return TOKEN


@pytest.fixture
async def maker(db_session_factory, monkeypatch):
    monkeypatch.setattr(internal_chat_stream, "AsyncSessionLocal", db_session_factory)
    return db_session_factory


@pytest.fixture
async def client(maker, internal_token):
    app = create_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://platform.test"
    ) as http:
        yield http


async def _seed_turn(
    maker: async_sessionmaker[AsyncSession],
    *,
    client_message_id: str = "client-1",
    operation_kind: StreamOperationKind = StreamOperationKind.MESSAGE,
    run_id: str | None = "run-77",
    accepted: tuple[str, int] | None = None,
) -> tuple[str, int, int]:
    async with maker() as db:
        member = Member(nickname="owner")
        voice = Voice(description="owner voice")
        character = Character(name="캐릭터", handle="character-owner", voice=voice)
        member_character = MemberCharacter(member=member, character=character)
        room = ChattingRoom(
            member=member, character=character, member_character=member_character
        )
        db.add(room)
        await db.flush()
        result = await ChatStreamLedger.admit(
            db,
            member_id=member.id,
            character_id=character.id,
            chatting_room_id=room.id,
            client_message_id=client_message_id,
            user_message="안녕",
            operation_kind=operation_kind,
        )
        turn_id = result.turn.id
        if run_id is not None:
            await ChatStreamLedger.bind_run(db, turn_id=turn_id, run_id=run_id)
        if accepted is not None:
            job_id, attempt = accepted
            await ChatStreamLedger.record_accepted(
                db,
                turn_id=turn_id,
                event_id=1,
                generation_job_id=job_id,
                attempt=attempt,
                execution_mode=GenerationExecutionMode.WORKER,
            )
        await db.commit()
        return turn_id, member.id, room.id


def _body(
    member_id: int,
    *,
    client_message_id: str = "client-1",
    job_id: Any = "job-1",
    attempt: int = 1,
    event_id: int = 9,
    event_type: str = "output_ready",
    turn_no: int = 3,
    data: dict[str, Any] | None = None,
    run_id: Any = "run-77",
) -> dict[str, Any]:
    if data is None:
        data = (
            {
                "generationJobId": job_id,
                "turnNo": turn_no,
                "attempt": attempt,
                "segments": [{"segmentId": "s-1", "text": "안녕, 잘 지냈어?"}],
            }
            if event_type == "output_ready"
            else {
                "generationJobId": job_id,
                "turnNo": turn_no,
                "attempt": attempt,
                "errorCode": "PROVIDER_TIMEOUT",
                "retryable": True,
            }
        )
    return {
        "userId": str(member_id),
        "clientMessageId": client_message_id,
        "generationJobId": job_id,
        "runId": run_id,
        "turnNo": turn_no,
        "generationAttempt": attempt,
        "executionMode": "worker",
        "eventId": event_id,
        "eventType": event_type,
        "data": data,
    }


async def _turn(maker, turn_id: str) -> ChatStreamTurn:
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        return turn


async def _turn_state(maker, turn_id: str) -> dict[str, Any]:
    turn = await _turn(maker, turn_id)
    return {
        column.name: getattr(turn, column.name)
        for column in ChatStreamTurn.__table__.columns
    }


async def _history(maker, room_id: int) -> list[ChattingHistory]:
    async with maker() as db:
        return list(
            await db.scalars(
                select(ChattingHistory)
                .where(ChattingHistory.chatting_room_id == room_id)
                .order_by(ChattingHistory.id)
            )
        )


def _terminal_logs(caplog) -> list[logging.LogRecord]:
    return [
        record
        for record in caplog.records
        if record.name == internal_chat_stream.__name__
        and record.message.startswith("chat stream terminal")
    ]


async def test_missing_or_wrong_token_is_rejected(client, maker):
    _, member_id, _ = await _seed_turn(maker)
    body = _body(member_id)

    assert (await client.post(PATH, json=body)).status_code == 401
    assert (
        await client.post(PATH, json=body, headers={"X-RQC-Internal-Token": "nope"})
    ).status_code == 401


async def test_empty_configured_token_rejects_everything(client, maker, monkeypatch):
    monkeypatch.setattr(get_settings(), "chat_svc_internal_token", "", raising=False)
    _, member_id, _ = await _seed_turn(maker)

    response = await client.post(
        PATH, json=_body(member_id), headers={"X-RQC-Internal-Token": ""}
    )
    assert response.status_code == 401


async def test_unknown_turn_is_404(client, maker):
    _, member_id, _ = await _seed_turn(maker)
    response = await client.post(
        PATH,
        json=_body(member_id, client_message_id="never-admitted"),
        headers={"X-RQC-Internal-Token": TOKEN},
    )
    assert response.status_code == 404


async def test_output_ready_writes_history_once_and_schedules_finalize(
    client, maker, monkeypatch
):
    turn_id, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    finalized: list[tuple] = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *args, **kwargs: finalized.append((args, kwargs)),
    )
    headers = {"X-RQC-Internal-Token": TOKEN}

    first = await client.post(PATH, json=_body(member_id), headers=headers)
    assert first.status_code == 200, first.text
    assert first.json() == {"outcome": "new"}

    turn = await _turn(maker, turn_id)
    assert turn.status == StreamTurnStatus.COMPLETED
    assert turn.terminal_event_id == 9
    assert turn.last_event_id == 9
    history = await _history(maker, room_id)
    assert [(h.sender_type, h.content) for h in history] == [
        ("user", "안녕"),
        ("character", "안녕, 잘 지냈어?"),
    ]
    assert finalized == [((member_id, turn.character_id, "run-77"), {"turn_no": 3})]

    # at-least-once: 같은 이벤트가 다시 와도 history 는 한 번만, 정산도 한 번만.
    replay = await client.post(PATH, json=_body(member_id), headers=headers)
    assert replay.status_code == 200
    assert replay.json() == {"outcome": "replay"}
    assert len(await _history(maker, room_id)) == 2
    assert len(finalized) == 1


async def test_output_ready_with_different_terminal_event_id_is_identity_conflict(
    client, maker, monkeypatch, caplog
):
    turn_id, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    finalized: list[tuple] = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *args, **kwargs: finalized.append((args, kwargs)),
    )
    headers = {"X-RQC-Internal-Token": TOKEN}

    first = await client.post(PATH, json=_body(member_id), headers=headers)
    assert first.status_code == 200, first.text
    before_turn = await _turn_state(maker, turn_id)
    before_history = [
        (row.id, row.sender_type, row.content)
        for row in await _history(maker, room_id)
    ]
    finalized.clear()
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        conflict = await client.post(
            PATH,
            json=_body(member_id, event_id=10),
            headers=headers,
        )

    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "GENERATION_IDENTITY_CONFLICT"
    assert await _turn_state(maker, turn_id) == before_turn
    assert [
        (row.id, row.sender_type, row.content)
        for row in await _history(maker, room_id)
    ] == before_history
    assert finalized == []
    assert _terminal_logs(caplog) == []


async def test_terminal_projection_logs_event_to_commit_lag(
    client, maker, monkeypatch, caplog
):
    event_time = datetime(2026, 9, 4, 9, 30, tzinfo=UTC)
    commit_time = datetime(2026, 9, 4, 9, 30, 1, 234000, tzinfo=UTC)
    _, member_id, _ = await _seed_turn(maker, accepted=("job-1", 1))
    monkeypatch.setattr(
        internal_chat_stream.chat_svc, "schedule_finalize", lambda *a, **k: None
    )

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return commit_time

    monkeypatch.setattr(internal_chat_stream, "datetime", FrozenDateTime, raising=False)
    body = _body(member_id)
    body["occurredAt"] = event_time.isoformat().replace("+00:00", "Z")

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        response = await client.post(
            PATH,
            json=body,
            headers={"X-RQC-Internal-Token": TOKEN},
        )

    assert response.status_code == 200, response.text
    record = next(
        record
        for record in caplog.records
        if record.message == "chat stream terminal delivered"
    )
    assert record.projection_lag_ms == 1234


async def test_naive_occurred_at_is_422_before_persistence(
    maker, internal_token, monkeypatch
):
    turn_id, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    monkeypatch.setattr(
        internal_chat_stream.chat_svc, "schedule_finalize", lambda *a, **k: None
    )
    body = _body(member_id)
    body["occurredAt"] = "2026-09-04T09:30:00"

    app = create_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://platform.test",
    ) as http:
        response = await http.post(
            PATH,
            json=body,
            headers={"X-RQC-Internal-Token": TOKEN},
        )

    turn = await _turn(maker, turn_id)
    assert (
        response.status_code,
        turn.status,
        await _history(maker, room_id),
    ) == (422, StreamTurnStatus.STREAMING, [])


async def test_future_aware_occurred_at_logs_zero_projection_lag(
    client, maker, monkeypatch, caplog
):
    event_time = datetime(2026, 9, 4, 9, 31, tzinfo=UTC)
    commit_time = datetime(2026, 9, 4, 9, 30, tzinfo=UTC)
    _, member_id, _ = await _seed_turn(maker, accepted=("job-1", 1))
    monkeypatch.setattr(
        internal_chat_stream.chat_svc, "schedule_finalize", lambda *a, **k: None
    )

    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return commit_time

    monkeypatch.setattr(internal_chat_stream, "datetime", FrozenDateTime)
    body = _body(member_id)
    body["occurredAt"] = event_time.isoformat().replace("+00:00", "Z")

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        response = await client.post(
            PATH,
            json=body,
            headers={"X-RQC-Internal-Token": TOKEN},
        )

    assert response.status_code == 200, response.text
    record = next(
        record
        for record in caplog.records
        if record.message == "chat stream terminal delivered"
    )
    assert record.projection_lag_ms == 0


async def test_terminal_before_relay_binds_attempt_identity(client, maker, monkeypatch):
    """중계가 accepted 를 더 이상 적지 않으므로 원장에 시도 신원이 없어도 받아야 한다."""
    turn_id, member_id, room_id = await _seed_turn(maker, run_id=None)
    monkeypatch.setattr(
        internal_chat_stream.chat_svc, "schedule_finalize", lambda *a, **k: None
    )

    response = await client.post(
        PATH,
        json=_body(member_id, job_id=1234, run_id=77),
        headers={"X-RQC-Internal-Token": TOKEN},
    )
    assert response.status_code == 200, response.text

    turn = await _turn(maker, turn_id)
    assert turn.status == StreamTurnStatus.COMPLETED
    assert turn.chat_svc_run_id == "77"
    assert turn.generation_job_id == "1234"
    assert turn.generation_attempt == 1
    assert turn.execution_mode == "worker"
    assert len(await _history(maker, room_id)) == 2


async def test_failed_marks_turn_failed_without_history(client, maker, monkeypatch):
    turn_id, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    finalized: list = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *a, **k: finalized.append(a),
    )

    response = await client.post(
        PATH,
        json=_body(member_id, event_type="failed"),
        headers={"X-RQC-Internal-Token": TOKEN},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"outcome": "new"}

    turn = await _turn(maker, turn_id)
    assert turn.status == StreamTurnStatus.FAILED
    assert turn.failure_code == "PROVIDER_TIMEOUT"
    assert turn.failure_retryable is True
    assert await _history(maker, room_id) == []
    assert finalized == []


async def test_failed_with_different_terminal_event_id_is_identity_conflict(
    client, maker, monkeypatch, caplog
):
    turn_id, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    finalized: list[tuple] = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *args, **kwargs: finalized.append((args, kwargs)),
    )
    headers = {"X-RQC-Internal-Token": TOKEN}

    first = await client.post(
        PATH,
        json=_body(member_id, event_type="failed", event_id=5),
        headers=headers,
    )
    assert first.status_code == 200, first.text
    before_turn = await _turn_state(maker, turn_id)
    finalized.clear()
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        conflict = await client.post(
            PATH,
            json=_body(member_id, event_type="failed", event_id=6),
            headers=headers,
        )

    assert conflict.status_code == 409
    assert conflict.json()["detail"]["code"] == "GENERATION_IDENTITY_CONFLICT"
    assert await _turn_state(maker, turn_id) == before_turn
    assert await _history(maker, room_id) == []
    assert finalized == []
    assert _terminal_logs(caplog) == []


async def test_exact_failed_replay_leaves_ledger_state_unchanged(
    client, maker, monkeypatch
):
    turn_id, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    finalized: list[tuple] = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *args, **kwargs: finalized.append((args, kwargs)),
    )
    headers = {"X-RQC-Internal-Token": TOKEN}
    body = _body(member_id, event_type="failed", event_id=5)

    first = await client.post(PATH, json=body, headers=headers)
    assert first.status_code == 200, first.text
    before_turn = await _turn_state(maker, turn_id)

    replay = await client.post(PATH, json=body, headers=headers)

    assert replay.status_code == 200, replay.text
    assert replay.json() == {"outcome": "replay"}
    assert await _turn_state(maker, turn_id) == before_turn
    assert await _history(maker, room_id) == []
    assert finalized == []


async def test_retry_attempt_after_retryable_failure_is_accepted(
    client, maker, monkeypatch
):
    turn_id, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    monkeypatch.setattr(
        internal_chat_stream.chat_svc, "schedule_finalize", lambda *a, **k: None
    )
    headers = {"X-RQC-Internal-Token": TOKEN}

    failed = await client.post(
        PATH, json=_body(member_id, event_type="failed", event_id=5), headers=headers
    )
    assert failed.status_code == 200

    retry = await client.post(
        PATH,
        json=_body(member_id, job_id="job-2", attempt=2, event_id=12),
        headers=headers,
    )
    assert retry.status_code == 200, retry.text
    assert retry.json() == {"outcome": "new"}

    turn = await _turn(maker, turn_id)
    assert turn.status == StreamTurnStatus.COMPLETED
    assert turn.generation_attempt == 2
    assert turn.generation_job_id == "job-2"
    assert len(await _history(maker, room_id)) == 2


async def test_malformed_retry_rolls_back_attempt_binding_and_terminal_changes(
    client, maker, monkeypatch, caplog
):
    turn_id, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    finalized: list = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *a, **k: finalized.append((a, k)),
    )
    headers = {"X-RQC-Internal-Token": TOKEN}

    failed = await client.post(
        PATH,
        json=_body(member_id, event_type="failed", event_id=5),
        headers=headers,
    )
    assert failed.status_code == 200
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        malformed_retry = await client.post(
            PATH,
            json=_body(
                member_id,
                job_id="job-2",
                attempt=2,
                event_id=12,
                data={
                    "generationJobId": "job-2",
                    "turnNo": 3,
                    "attempt": 2,
                    "segments": [],
                },
            ),
            headers=headers,
        )

    assert malformed_retry.status_code == 422
    turn = await _turn(maker, turn_id)
    assert turn.status == StreamTurnStatus.FAILED
    assert turn.generation_attempt == 1
    assert turn.generation_job_id == "job-1"
    assert turn.failure_code == "PROVIDER_TIMEOUT"
    assert turn.failure_retryable is True
    assert turn.terminal_event_id == 5
    assert await _history(maker, room_id) == []
    assert finalized == []
    assert _terminal_logs(caplog) == []


async def test_stale_attempt_is_acknowledged_as_obsolete_without_side_effects(
    client, maker, monkeypatch, caplog
):
    turn_id, member_id, room_id = await _seed_turn(maker, accepted=("job-2", 2))
    finalized: list = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *a, **k: finalized.append((a, k)),
    )
    history_count = len(await _history(maker, room_id))

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        response = await client.post(
            PATH,
            json=_body(member_id, job_id="job-1", attempt=1),
            headers={"X-RQC-Internal-Token": TOKEN},
        )
    assert response.status_code == 200
    assert response.json() == {"outcome": "obsolete"}

    turn = await _turn(maker, turn_id)
    assert turn.status == StreamTurnStatus.STREAMING
    assert turn.generation_attempt == 2
    assert len(await _history(maker, room_id)) == history_count
    assert finalized == []
    assert _terminal_logs(caplog) == []


async def test_different_job_on_same_attempt_is_409(
    client, maker, monkeypatch, caplog
):
    _, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    finalized: list = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *a, **k: finalized.append((a, k)),
    )

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        response = await client.post(
            PATH,
            json=_body(member_id, job_id="job-other", attempt=1),
            headers={"X-RQC-Internal-Token": TOKEN},
        )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "GENERATION_IDENTITY_CONFLICT"
    assert await _history(maker, room_id) == []
    assert finalized == []
    assert _terminal_logs(caplog) == []


async def test_forbidden_attempt_jump_is_identity_conflict_without_side_effects(
    client, maker, monkeypatch, caplog
):
    _, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    finalized: list = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *a, **k: finalized.append((a, k)),
    )

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        response = await client.post(
            PATH,
            json=_body(member_id, job_id="job-3", attempt=3),
            headers={"X-RQC-Internal-Token": TOKEN},
        )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "GENERATION_IDENTITY_CONFLICT"
    assert await _history(maker, room_id) == []
    assert finalized == []
    assert _terminal_logs(caplog) == []


async def test_unbound_turn_rejects_attempt_two_as_identity_conflict(
    client, maker, monkeypatch, caplog
):
    turn_id, member_id, room_id = await _seed_turn(maker)
    finalized: list = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *a, **k: finalized.append((a, k)),
    )

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        response = await client.post(
            PATH,
            json=_body(member_id, job_id="job-2", attempt=2),
            headers={"X-RQC-Internal-Token": TOKEN},
        )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "GENERATION_IDENTITY_CONFLICT"
    turn = await _turn(maker, turn_id)
    assert turn.status == StreamTurnStatus.PENDING
    assert turn.generation_attempt == 0
    assert turn.generation_job_id is None
    assert await _history(maker, room_id) == []
    assert finalized == []
    assert _terminal_logs(caplog) == []


async def test_unbound_attempt_one_rejects_established_run_mismatch(
    client, maker, monkeypatch, caplog
):
    turn_id, member_id, room_id = await _seed_turn(maker, run_id="run-owner")
    finalized: list = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *a, **k: finalized.append((a, k)),
    )

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        response = await client.post(
            PATH,
            json=_body(member_id, run_id="run-foreign"),
            headers={"X-RQC-Internal-Token": TOKEN},
        )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "GENERATION_IDENTITY_CONFLICT"
    turn = await _turn(maker, turn_id)
    assert turn.status == StreamTurnStatus.PENDING
    assert turn.generation_attempt == 0
    assert turn.generation_job_id is None
    assert turn.chat_svc_run_id == "run-owner"
    assert await _history(maker, room_id) == []
    assert finalized == []
    assert _terminal_logs(caplog) == []


async def test_initial_delivery_binds_run_and_later_run_mismatch_is_rejected(
    client, maker, monkeypatch, caplog
):
    turn_id, member_id, room_id = await _seed_turn(maker, run_id=None)
    finalized: list = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *a, **k: finalized.append((a, k)),
    )
    headers = {"X-RQC-Internal-Token": TOKEN}

    first = await client.post(
        PATH,
        json=_body(member_id, event_type="failed", event_id=5, run_id="run-first"),
        headers=headers,
    )
    assert first.status_code == 200
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        mismatch = await client.post(
            PATH,
            json=_body(
                member_id,
                event_type="failed",
                event_id=6,
                run_id="run-other",
            ),
            headers=headers,
        )

    assert mismatch.status_code == 409
    assert mismatch.json()["detail"]["code"] == "GENERATION_IDENTITY_CONFLICT"
    turn = await _turn(maker, turn_id)
    assert turn.status == StreamTurnStatus.FAILED
    assert turn.generation_attempt == 1
    assert turn.generation_job_id == "job-1"
    assert turn.chat_svc_run_id == "run-first"
    assert await _history(maker, room_id) == []
    assert finalized == []
    assert _terminal_logs(caplog) == []


async def test_different_run_on_same_attempt_is_identity_conflict(
    client, maker, monkeypatch, caplog
):
    _, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    finalized: list = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *a, **k: finalized.append((a, k)),
    )

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        response = await client.post(
            PATH,
            json=_body(member_id, run_id="run-other"),
            headers={"X-RQC-Internal-Token": TOKEN},
        )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "GENERATION_IDENTITY_CONFLICT"
    assert await _history(maker, room_id) == []
    assert finalized == []
    assert _terminal_logs(caplog) == []


async def test_stale_run_on_retry_is_identity_conflict_without_side_effects(
    client, maker, monkeypatch, caplog
):
    turn_id, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    finalized: list = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *a, **k: finalized.append((a, k)),
    )
    headers = {"X-RQC-Internal-Token": TOKEN}

    failed = await client.post(
        PATH,
        json=_body(member_id, event_type="failed", event_id=5),
        headers=headers,
    )
    assert failed.status_code == 200
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        response = await client.post(
            PATH,
            json=_body(
                member_id,
                job_id="job-2",
                attempt=2,
                event_id=12,
                run_id="run-other",
            ),
            headers=headers,
        )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "GENERATION_IDENTITY_CONFLICT"
    turn = await _turn(maker, turn_id)
    assert turn.status == StreamTurnStatus.FAILED
    assert turn.generation_attempt == 1
    assert turn.generation_job_id == "job-1"
    assert await _history(maker, room_id) == []
    assert finalized == []
    assert _terminal_logs(caplog) == []


async def test_concurrent_attempt_advance_reclassifies_current_delivery_as_obsolete(
    client, maker, monkeypatch, caplog
):
    turn_id, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    finalized: list = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *a, **k: finalized.append((a, k)),
    )
    persist_terminal_attempt = internal_chat_stream.persist_terminal_attempt

    async def advance_before_persist(*args, **kwargs):
        async with maker() as db:
            turn = await ChatStreamLedger.lock_terminal(db, turn_id=turn_id)
            assert turn is not None
            await ChatStreamLedger.record_terminal_failure(
                db,
                turn=turn,
                event_id=10,
                attempt=1,
                code="RETRYABLE_FAILURE",
                retryable=True,
            )
            await ChatStreamLedger.record_accepted(
                db,
                turn_id=turn_id,
                event_id=11,
                generation_job_id="job-2",
                attempt=2,
                execution_mode=GenerationExecutionMode.WORKER,
            )
            await db.commit()
        return await persist_terminal_attempt(*args, **kwargs)

    monkeypatch.setattr(
        internal_chat_stream, "persist_terminal_attempt", advance_before_persist
    )

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        response = await client.post(
            PATH,
            json=_body(member_id, job_id="job-1", attempt=1, event_id=9),
            headers={"X-RQC-Internal-Token": TOKEN},
        )

    assert response.status_code == 200
    assert response.json() == {"outcome": "obsolete"}
    turn = await _turn(maker, turn_id)
    assert turn.status == StreamTurnStatus.STREAMING
    assert turn.generation_attempt == 2
    assert turn.generation_job_id == "job-2"
    assert await _history(maker, room_id) == []
    assert finalized == []
    assert _terminal_logs(caplog) == []


async def test_output_ready_after_failed_same_attempt_is_409_without_side_effects(
    client, maker, monkeypatch, caplog
):
    _, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    finalized: list = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *a, **k: finalized.append((a, k)),
    )
    headers = {"X-RQC-Internal-Token": TOKEN}

    failed = await client.post(
        PATH,
        json=_body(member_id, event_type="failed", event_id=5),
        headers=headers,
    )
    assert failed.status_code == 200
    caplog.clear()

    with caplog.at_level(logging.INFO, logger=internal_chat_stream.__name__):
        late = await client.post(
            PATH, json=_body(member_id, event_id=6), headers=headers
        )
    assert late.status_code == 409
    assert await _history(maker, room_id) == []
    assert finalized == []
    assert _terminal_logs(caplog) == []


async def test_malformed_segments_are_422_permanent(client, maker):
    turn_id, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))

    response = await client.post(
        PATH,
        json=_body(
            member_id,
            data={"generationJobId": "job-1", "turnNo": 3, "attempt": 1, "segments": []},
        ),
        headers={"X-RQC-Internal-Token": TOKEN},
    )
    assert response.status_code == 422
    assert response.json()["detail"]["outcome"] == "rejected"
    turn = await _turn(maker, turn_id)
    assert turn.status == StreamTurnStatus.STREAMING
    assert await _history(maker, room_id) == []


async def test_non_terminal_event_type_is_422(client, maker):
    _, member_id, _ = await _seed_turn(maker, accepted=("job-1", 1))
    response = await client.post(
        PATH,
        json=_body(member_id, event_type="sentence"),
        headers={"X-RQC-Internal-Token": TOKEN},
    )
    assert response.status_code == 422


async def test_opening_turn_writes_character_line_only_and_never_finalizes(
    client, maker, monkeypatch
):
    turn_id, member_id, room_id = await _seed_turn(
        maker,
        client_message_id="opening-1",
        operation_kind=StreamOperationKind.OPENING,
        accepted=("job-open", 1),
    )
    finalized: list = []
    monkeypatch.setattr(
        internal_chat_stream.chat_svc,
        "schedule_finalize",
        lambda *a, **k: finalized.append(a),
    )

    response = await client.post(
        PATH,
        json=_body(
            member_id,
            client_message_id="opening-1",
            job_id="job-open",
            turn_no=0,
            data={
                "generationJobId": "job-open",
                "turnNo": 0,
                "attempt": 1,
                "source": "generated",
                "segments": [{"segmentId": "s-0", "text": "처음 뵙겠습니다"}],
            },
        ),
        headers={"X-RQC-Internal-Token": TOKEN},
    )
    assert response.status_code == 200, response.text

    turn = await _turn(maker, turn_id)
    assert turn.status == StreamTurnStatus.COMPLETED
    assert [(h.sender_type, h.content) for h in await _history(maker, room_id)] == [
        ("character", "처음 뵙겠습니다")
    ]
    assert finalized == []


async def test_concurrent_duplicate_deliveries_write_history_once(
    tmp_path, internal_token, monkeypatch
):
    # 메모리 SQLite 는 연결 하나를 나눠 쓰므로 동시 트랜잭션을 못 연다. 파일로 연다.
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'terminal.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(internal_chat_stream, "AsyncSessionLocal", maker)
    _, member_id, room_id = await _seed_turn(maker, accepted=("job-1", 1))
    monkeypatch.setattr(
        internal_chat_stream.chat_svc, "schedule_finalize", lambda *a, **k: None
    )
    headers = {"X-RQC-Internal-Token": TOKEN}

    try:
        app = create_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://platform.test"
        ) as http:
            responses = await asyncio.gather(
                *(http.post(PATH, json=_body(member_id), headers=headers) for _ in range(3))
            )
        assert sorted(r.status_code for r in responses) == [200, 200, 200]
        assert sorted(r.json()["outcome"] for r in responses) == ["new", "replay", "replay"]
        assert len(await _history(maker, room_id)) == 2
    finally:
        await engine.dispose()
