from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import BigInteger, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

import app.models  # noqa: F401
from app.api.routes.conversation_stream import get_stream_member_id
from app.api.routes import conversation_stream
from app.api.routes.conversation_stream import _opening_client_message_id
from app.api.schemas.chat_stream import OpeningStreamRequest
from app.config import Settings
from app.db.base import Base
from app.main import create_app
from app.models.character.character import Character
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.character.character_stage import CharacterStage
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.services.chat_stream.capacity import StreamCapacity
from app.services.chat_stream.ledger import ChatStreamLedger, ClientMessageIdReused
from app.services.chat_stream.persistence import persist_terminal
from app.services.chat_stream.sse import normalize_public_frame
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    NormalizedStreamFrame,
    OpeningSource,
    ParsedSSEFrame,
    RelayContractState,
    StreamOperationKind,
    UpstreamProtocolError,
)
from app.services.chat_stream.upstream import ChatSvcUpstream, ManagedUpstream
from tests.test_conversation_stream_api import BytesStream, _request


OPENING_PATH = "/api/v1/conversations/luna/opening:stream"


@compiles(BigInteger, "sqlite")
def _sqlite_bigint(type_, compiler, **kw):  # noqa: ARG001
    return "INTEGER"


@pytest.fixture
async def maker(monkeypatch):
    from tests.finalization_helpers import stub_run_identity
    stub_run_identity(monkeypatch)
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield factory
    await engine.dispose()


def test_opening_request_allows_only_optional_tts_client_id():
    assert OpeningStreamRequest().tts_client_id is None
    assert OpeningStreamRequest(ttsClientId="tts-1").tts_client_id == "tts-1"

    invalid_fields = (
        ("message", "hello"),
        ("clientMessageId", "c-1"),
        ("stage", 1),
    )
    for field, value in invalid_fields:
        with pytest.raises(ValidationError):
            OpeningStreamRequest.model_validate({field: value})
    with pytest.raises(ValidationError):
        OpeningStreamRequest(ttsClientId="x" * 256)


@pytest.mark.asyncio
async def test_opening_http_validation_does_not_echo_forbidden_value(monkeypatch):
    cases = (
        ("message", "opening-user-text-secret-7f621d6f", "extra_forbidden"),
        ("clientMessageId", "opening-client-id-secret-884f", "extra_forbidden"),
        ("ttsClientId", {"private": "opening-tts-id-secret-31cd"}, "string_type"),
    )
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "true")
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    app.dependency_overrides[get_stream_member_id] = lambda: 42
    try:
        for field, value, error_type in cases:
            response = await _request(
                app,
                "POST",
                OPENING_PATH,
                json={field: value},
            )
            assert response.status_code == 422
            assert response.json() == {
                "detail": [
                    {
                        "type": error_type,
                        "loc": ["body", field],
                    }
                ]
            }
            secret = value if isinstance(value, str) else value["private"]
            assert secret not in response.text
    finally:
        get_settings.cache_clear()


def test_opening_client_message_id_hashes_opaque_run_id_deterministically():
    exact = _opening_client_message_id("run-1")
    repeated = _opening_client_message_id("run-1")
    padded = _opening_client_message_id(" run-1 ")

    assert exact == repeated
    assert exact == "opening:" + hashlib.sha256(b"run-1").hexdigest()
    assert padded == "opening:" + hashlib.sha256(b" run-1 ").hexdigest()
    assert exact != padded


@pytest.mark.asyncio
async def test_open_opening_sends_no_user_message_and_only_internal_headers():
    captured = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured.update(
            method=request.method,
            path=request.url.path,
            body=json.loads(request.content),
            user_id=request.headers.get("x-user-id"),
            token=request.headers.get("x-rqc-internal-token"),
        )
        return httpx.Response(200, content=b"")

    settings = Settings(
        _env_file=None,
        chat_svc_base_url="http://chat-svc.test",
        chat_svc_internal_token="internal-secret",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        managed = await ChatSvcUpstream(client, settings).open_opening(
            member_id=9,
            run_id="run-1",
            client_message_id="opening:test",
            tts_client_id="tts-1",
        )
        await managed.aclose()

    assert captured == {
        "method": "POST",
        "path": "/v1/runs/run-1/opening:stream",
        "body": {"clientMessageId": "opening:test", "ttsClientId": "tts-1"},
        "user_id": "9",
        "token": "internal-secret",
    }


@pytest.mark.parametrize("source", list(OpeningSource))
def test_opening_contract_accepts_turn_zero_and_known_sources(source):
    state = RelayContractState(
        generation_job_id="job-1",
        attempt=1,
        execution_mode=GenerationExecutionMode.INLINE,
        last_event_id=1,
        operation_kind=StreamOperationKind.OPENING,
    )
    frame = ParsedSSEFrame(
        raw=b"private",
        event="output_ready",
        event_id=2,
        data={
            "generationJobId": "job-1",
            "turnNo": 0,
            "attempt": 1,
            "segments": [{"segmentId": "segment-1", "text": "hello"}],
            "source": source.value,
        },
    )

    normalized = normalize_public_frame(frame, state)

    assert normalized.data["turnNo"] == 0
    assert normalized.data["source"] == source.value


@pytest.mark.parametrize(
    ("turn_no", "source"),
    [(1, "generated"), (0, "unknown")],
)
def test_opening_contract_rejects_nonzero_turn_or_unknown_source(turn_no, source):
    state = RelayContractState(
        generation_job_id="job-1",
        attempt=1,
        execution_mode=GenerationExecutionMode.INLINE,
        last_event_id=1,
        operation_kind=StreamOperationKind.OPENING,
    )
    frame = ParsedSSEFrame(
        raw=b"private",
        event="output_ready",
        event_id=2,
        data={
            "generationJobId": "job-1",
            "turnNo": turn_no,
            "attempt": 1,
            "segments": [{"segmentId": "segment-1", "text": "hello"}],
            "source": source,
        },
    )

    with pytest.raises(UpstreamProtocolError):
        normalize_public_frame(frame, state)


def _terminal_message_state() -> RelayContractState:
    """종단(`output_ready`)을 이미 지난 턴의 계약 상태. 칩은 이 뒤에 온다."""
    return RelayContractState(
        generation_job_id="job-1",
        attempt=1,
        execution_mode=GenerationExecutionMode.INLINE,
        last_event_id=1,
        terminal=True,
    )


def test_chip_after_terminal_is_still_normalized():
    """칩(`assessment_ready`)은 종단 뒤에 정상적으로 온다 — 그 하나만 예외다.

    chat-svc 계약은 이 프레임이 `output_ready` 앞뒤 어디든 올 수 있다고 적는다.
    종단 뒤 프레임 거부 규칙이 이벤트를 통째로 막으면 공략도 게이지가 앱까지
    도달하지 못한다. 종단 상태 자체는 그대로 둔다 — 칩이 왔다고 이 턴의 종단이
    무효가 되는 것이 아니다.
    """
    state = _terminal_message_state()

    normalized = normalize_public_frame(
        ParsedSSEFrame(
            raw=b"private",
            event="assessment_ready",
            event_id=2,
            data={
                "generationJobId": "job-1",
                "runId": "run-1",
                "turnNo": 1,
                "affinity": {"score": 42, "target": 60},
            },
        ),
        state,
    )

    assert normalized.event == "assessment_ready"
    assert normalized.terminal is False
    # `attempt` 는 중계 상태의 값으로 채운다(칩에는 없다).
    assert normalized.attempt == 1
    assert normalized.data["affinity"] == {"score": 42, "target": 60}
    # 칩이 왔다고 종단이 풀리지 않는다.
    assert state.terminal is True


def test_sentence_after_terminal_is_still_rejected():
    """예외는 칩 하나뿐이다. 다른 업무 이벤트는 예전처럼 계약 위반으로 죽는다."""
    with pytest.raises(UpstreamProtocolError, match="event followed terminal"):
        normalize_public_frame(
            ParsedSSEFrame(
                raw=b"private",
                event="sentence",
                event_id=2,
                data={
                    "generationJobId": "job-1",
                    "turnNo": 1,
                    "attempt": 1,
                    "seq": 0,
                    "segmentId": "segment-1",
                    "text": "late",
                },
            ),
            _terminal_message_state(),
        )


async def _seed_room(maker):
    async with maker() as db:
        member = Member(id=42, nickname="owner")
        character = Character(
            name="Luna",
            handle="luna",
            chat_enabled=True,
        )
        character.stages.extend(
            CharacterStage(mode="MISSION" if number <= 3 else "FREE_CHAT", entry_relationship_stage={1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}.get(number, "DATING"), title=f"{number}장", goal=f"{number}장 목표", turn_limit=15 if number <= 3 else None, chat_content_revision=f"chapter-{number}-v1", synced_at=datetime.now(timezone.utc), stage_no=number)
            for number in (1, 2, 3, 4)
        )
        room = ChattingRoom(
            member=member,
            character=character,
            member_character=MemberCharacter(member=member, character=character),
        )
        db.add(room)
        await db.commit()
        return member.id, character.id, room.id


async def _bind_attempt(maker, turn_id: str) -> None:
    async with maker() as db:
        await ChatStreamLedger.record_accepted(
            db,
            turn_id=turn_id,
            event_id=1,
            generation_job_id="job-1",
            attempt=1,
            execution_mode=GenerationExecutionMode.INLINE,
        )
        await db.commit()


def _output_ready(text: str = "opening") -> NormalizedStreamFrame:
    return NormalizedStreamFrame(
        raw=b"output",
        event="output_ready",
        event_id=2,
        generation_job_id="job-1",
        attempt=1,
        data={
            "generationJobId": "job-1",
            "turnNo": 0,
            "attempt": 1,
            "segments": [{"segmentId": "segment-1", "text": text}],
            "source": "generated",
        },
        terminal=True,
    )


@pytest.mark.asyncio
async def test_opening_persistence_is_character_only_and_late_opening_is_skipped(
    maker,
):
    member_id, character_id, room_id = await _seed_room(maker)
    async with maker() as db:
        opening = await ChatStreamLedger.admit(
            db,
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=room_id,
            client_message_id="opening:one",
            user_message="",
            operation_kind=StreamOperationKind.OPENING,
        )
        await ChatStreamLedger.bind_run(db, turn_id=opening.turn.id, run_id="run-1")
        await db.commit()

    await _bind_attempt(maker, opening.turn.id)
    first_opening_occurred_at = datetime(
        2026, 9, 4, 9, 30, tzinfo=timezone.utc
    )
    await persist_terminal(
        maker,
        opening.turn.id,
        _output_ready("first opening"),
        occurred_at=first_opening_occurred_at,
    )

    async with maker() as db:
        rows = list(
            await db.scalars(select(ChattingHistory).order_by(ChattingHistory.id))
        )
        assert [
            (row.sender_type, row.content, row.chat_stream_turn_id, row.chat_segment_index)
            for row in rows
        ] == [
            ("character", None, opening.turn.id, 0)
        ]
        assert rows[0].occurred_at is not None
        assert rows[0].occurred_at.replace(tzinfo=timezone.utc) == (
            first_opening_occurred_at
        )

        message = await ChatStreamLedger.admit(
            db,
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=room_id,
            client_message_id="message:one",
            user_message="hello",
            operation_kind=StreamOperationKind.MESSAGE,
        )
        message.turn.chat_svc_run_id = "run-2"
        message.turn.status = "completed"
        late = await ChatStreamLedger.admit(
            db,
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=room_id,
            client_message_id="opening:late",
            user_message="",
            operation_kind=StreamOperationKind.OPENING,
        )
        late.turn.chat_svc_run_id = "run-2"
        await db.commit()

    await _bind_attempt(maker, late.turn.id)
    await persist_terminal(
        maker,
        late.turn.id,
        _output_ready("late opening"),
        occurred_at=datetime(2026, 9, 4, 9, 31, tzinfo=timezone.utc),
    )
    async with maker() as db:
        contents = list(
            await db.scalars(
                select(ChattingHistory.content).order_by(ChattingHistory.id)
            )
        )
    assert contents == [None]


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [OpeningSource.PINNED.value, OpeningSource.GENERATED.value])
@pytest.mark.parametrize("same_admission_time", [False, True])
async def test_first_opening_recovered_after_message_keeps_history_and_latest_pointer(
    maker, source, same_admission_time,
):
    from app.services.chat_stream.persistence import (
        TerminalPersistenceOutcome,
        persist_terminal_attempt,
    )
    from app.services.conversation.timeline import logical_time_sql

    member_id, character_id, room_id = await _seed_room(maker)
    message_admitted_at = datetime(2026, 9, 4, 9, 30, tzinfo=timezone.utc)
    opening_admitted_at = message_admitted_at - timedelta(
        seconds=0 if same_admission_time else 2,
    )
    opening_occurred_at = message_admitted_at + timedelta(
        seconds=1 if same_admission_time else -1,
    )
    message_occurred_at = message_admitted_at + timedelta(seconds=2)
    async with maker() as db:
        opening = await ChatStreamLedger.admit(
            db, member_id=member_id, character_id=character_id,
            chatting_room_id=room_id, client_message_id="opening:first",
            user_message="", operation_kind=StreamOperationKind.OPENING,
        )
        opening.turn.created_at = opening_admitted_at
        await ChatStreamLedger.bind_run(db, turn_id=opening.turn.id, run_id="run-1")
        await db.commit()

    # Earlier admission models a greeting delivered before the first message.
    # Equal admission timestamps establish no order; that case checks retention
    # and canonical event ordering without claiming greeting-before-user order.
    # In both cases finite opening recovery follows message persistence.
    async with maker() as db:
        message = await ChatStreamLedger.admit(
            db, member_id=member_id, character_id=character_id,
            chatting_room_id=room_id, client_message_id="message:first",
            user_message="hello", operation_kind=StreamOperationKind.MESSAGE,
        )
        message.turn.created_at = message_admitted_at
        await ChatStreamLedger.bind_run(db, turn_id=message.turn.id, run_id="run-1")
        await db.commit()
    message_frame = NormalizedStreamFrame(
        raw=b"output", event="output_ready", event_id=4,
        generation_job_id="message-job", attempt=1, terminal=True,
        data={
            "generationJobId": "message-job", "turnNo": 1, "attempt": 1,
            "segments": [{"segmentId": "reply-1", "text": "canonical reply"}],
        },
    )
    result = await persist_terminal_attempt(
        maker, message.turn.id, message_frame, occurred_at=message_occurred_at,
        run_id="run-1", execution_mode=GenerationExecutionMode.INLINE,
    )
    assert result.persistence is TerminalPersistenceOutcome.NEW
    async with maker() as db:
        original_latest = (await db.get(ChattingRoom, room_id)).last_chatting_id
        assert original_latest is not None

    opening_frame = _output_ready("canonical first greeting")
    opening_frame.data["source"] = source
    for expected_outcome in (TerminalPersistenceOutcome.NEW, TerminalPersistenceOutcome.REPLAY):
        result = await persist_terminal_attempt(
            maker, opening.turn.id, opening_frame, occurred_at=opening_occurred_at,
            run_id="run-1", execution_mode=GenerationExecutionMode.INLINE,
        )
        assert result.persistence is expected_outcome
        async with maker() as db:
            history = list(await db.scalars(
                select(ChattingHistory).where(ChattingHistory.chatting_room_id == room_id)
                .order_by(logical_time_sql(), ChattingHistory.id)
            ))
            first_refs = [(opening.turn.id, 0), (message.turn.id, -1)]
            if same_admission_time:
                first_refs.reverse()
            assert [(row.chat_stream_turn_id, row.chat_segment_index) for row in history] == (
                first_refs + [(message.turn.id, 0)]
            )
            greeting = next(row for row in history if row.chat_stream_turn_id == opening.turn.id)
            assert greeting.sender_type == "character"
            assert greeting.occurred_at.replace(tzinfo=timezone.utc) == opening_occurred_at
            assert all(row.content is None for row in history)
            assert (await db.get(ChattingRoom, room_id)).last_chatting_id == original_latest


@pytest.mark.asyncio
async def test_ledger_rejects_reusing_message_identity_for_opening(maker):
    member_id, character_id, room_id = await _seed_room(maker)
    async with maker() as db:
        await ChatStreamLedger.admit(
            db,
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=room_id,
            client_message_id="same-id",
            user_message="",
            operation_kind=StreamOperationKind.MESSAGE,
        )
        await db.commit()
    async with maker() as db:
        with pytest.raises(ClientMessageIdReused):
            await ChatStreamLedger.admit(
                db,
                member_id=member_id,
                character_id=character_id,
                chatting_room_id=room_id,
                client_message_id="same-id",
                user_message="",
                operation_kind=StreamOperationKind.OPENING,
            )


class _OpeningUpstream:
    def __init__(self, chunks):
        self.chunks = chunks
        self.opening_calls = []

    async def open_opening(self, **kwargs):
        self.opening_calls.append(kwargs)
        return ManagedUpstream(
            httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=BytesStream(self.chunks),
            )
        )

    async def open_events(self, **kwargs):
        return await self.open_opening(**kwargs)


def _stub_opening_result(monkeypatch, upstream, *, mode="inline"):
    terminal = next(chunk for chunk in reversed(upstream.chunks) if b"event: output_ready" in chunk)
    data = json.loads(next(line[6:] for line in terminal.splitlines() if line.startswith(b"data: ")))
    event_id = int(next(line[4:] for line in terminal.splitlines() if line.startswith(b"id: ")))
    async def result(member_id, run_id, client_message_id):
        return 200, dict(runId=run_id, clientMessageId=client_message_id,
            generationJobId=data['generationJobId'], attempt=data['attempt'], turnNo=0,
            executionMode=mode, status='ready', userMessage=None,
            terminal=dict(eventId=event_id, eventType='output_ready',
                occurredAt='2026-09-09T00:00:00Z', data=data))
    monkeypatch.setattr(conversation_stream.chat_svc, 'generation_result', result)


@pytest.mark.asyncio
@pytest.mark.parametrize('with_receipt', [False, True])
async def test_opening_route_commits_canonical_output_before_delivery(
    monkeypatch, maker, with_receipt
):
    _, character_id, _ = await _seed_room(maker)
    async with maker() as db:
        character_uid = (await db.get(Character, character_id)).character_uid
    # 저작 첫 마디는 chat-svc 가 생성 시도 없이 `output_ready` 하나로 보낸다 —
    # 실제 chat-svc 합성 오프닝 출력의 모양 그대로다(`accepted` 없음).
    upstream = _OpeningUpstream(
        [
            b'id: 2\nevent: output_ready\ndata: {"generationJobId":"job-1",'
            b'"runId":"run-1","turnNo":0,"attempt":1,"executionMode":"inline",'
            b'"segments":[{"segmentId":"segment-1","text":"hello"}],'
            b'"source":"pinned","openingAssetId":"api-svc/characters/2/openings/stage-1.mp3"}\n\n',
        ]
    )
    if with_receipt:
        from tests.test_run_event_application import signed
        body = json.loads(next(line[6:] for line in upstream.chunks[0].splitlines() if line.startswith(b'data: ')))
        body['runEvent'] = signed(dict(eventId='generation:2', eventKind='GENERATION_TERMINAL', schemaVersion=1,
            ownerId='42', runId='run-1', characterUid=str(character_uid),
            chapterUid='11111111-1111-4111-8111-111111111111', stateVersion=1,
            committedAt='2026-09-09T00:00:00Z', jobId='job-1', attempt=1, turnNo=0,
            terminalEventId='2', outcome='READY', segmentCount=1,
            canonicalResultRef=dict(ownerId='42',runId='run-1',jobId='job-1',attempt=1,terminalEventId='2')))
        upstream.chunks = [b'id: 2\nevent: output_ready\ndata: ' + json.dumps(body).encode() + b'\n\n']
        async def no_get(*args, **kwargs):
            pytest.fail('pinned receipt terminal must not fetch canonical body')
        monkeypatch.setattr(conversation_stream.chat_svc, 'generation_result', no_get)
        monkeypatch.setenv('CHAT_RUN_EVENTS_ENABLED', 'true')
    else:
        _stub_opening_result(monkeypatch, upstream, mode="inline")
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "true")
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.example.test")
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", maker)

    async def ensure_run(member_id, ledger_character_id, received_character_uid):
        assert (member_id, ledger_character_id, received_character_uid) == (
            42,
            character_id,
            character_uid,
        )
        return "run-1"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run", ensure_run)
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    app.state.chat_stream_upstream = upstream
    app.state.chat_stream_capacity = StreamCapacity(limit=1)
    app.dependency_overrides[get_stream_member_id] = lambda: 42
    try:
        response = await _request(app, "POST", OPENING_PATH, json={})
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert response.content == (
        b'id: 2\nevent: output_ready\ndata: {"generationJobId":"job-1","turnNo":0,'
        b'"attempt":1,"segments":[{"segmentId":"segment-1","text":"hello"}],'
        b'"source":"pinned","executionMode":"inline",'
        b'"openingAssetId":"api-svc/characters/2/openings/stage-1.mp3",'
        b'"audioUrl":null}\n\n'
    )
    assert b"runId" not in response.content
    from app.models import ChatRunFinalization

    async with maker() as db:
        jobs = list(await db.scalars(select(ChatRunFinalization)))
    assert all(job.state == "idle" and job.request_version == 0 for job in jobs)
    # The opening terminal is delivered only after its character reference commits.
    async with maker() as db:
        histories = list(await db.scalars(select(ChattingHistory)))
    assert len(histories) == 1
    assert histories[0].sender_type == "character"


class _StubOpeningAudio:
    """voice-svc 를 묻는 대신 정해진 답을 낸다. `calls` 에 물어본 UUID 가 쌓인다."""

    def __init__(self, url):
        self.url = url
        self.calls = []

    async def public_url(self, opening_id):
        self.calls.append(opening_id)
        return self.url


_OPENING_ID = "3da9908e-7876-4fca-a515-dafd50a459af"
_OPENING_URL = f"https://cdn.example.test/voice-svc/public/openings/{_OPENING_ID}.mp3"


def _uuid_opening_upstream():
    return _OpeningUpstream(
        [
            b'id: 2\nevent: output_ready\ndata: {"generationJobId":"job-1",'
            b'"runId":"run-1","turnNo":0,"attempt":1,"executionMode":"inline",'
            b'"segments":[{"segmentId":"segment-1","text":"hello"}],'
            b'"source":"pinned","openingAssetId":"' + _OPENING_ID.encode() + b'"}\n\n',
        ]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("resolved_url", [_OPENING_URL, None], ids=["resolved", "unresolved"])
async def test_opening_route_resolves_uuid_audio_ref_through_voice_svc(
    monkeypatch, maker, resolved_url
):
    """`openingAssetId` 가 voice-svc 오프닝 발행 기록 UUID 면 중계가 voice-svc 로 풀어 `audioUrl` 을 채운다.

    해석 실패는 오프닝을 깨지 않는다 — 200 에 `audioUrl: null`(자막만) 이다.
    """
    _, character_id, _ = await _seed_room(maker)
    upstream = _uuid_opening_upstream()
    _stub_opening_result(monkeypatch, upstream, mode="inline")
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "true")
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.example.test")
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", maker)

    async def ensure_run(*args):
        return "run-1"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run", ensure_run)
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    app.state.chat_stream_upstream = upstream
    app.state.chat_stream_capacity = StreamCapacity(limit=1)
    audio = _StubOpeningAudio(resolved_url)
    app.state.opening_audio_resolver = audio
    app.dependency_overrides[get_stream_member_id] = lambda: 42
    try:
        response = await _request(app, "POST", OPENING_PATH, json={})
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    expected_url = b'"' + resolved_url.encode() + b'"' if resolved_url else b"null"
    assert response.content == (
        b'id: 2\nevent: output_ready\ndata: {"generationJobId":"job-1","turnNo":0,'
        b'"attempt":1,"segments":[{"segmentId":"segment-1","text":"hello"}],'
        b'"source":"pinned","executionMode":"inline",'
        b'"openingAssetId":"' + _OPENING_ID.encode() + b'",'
        b'"audioUrl":' + expected_url + b"}\n\n"
    )
    assert audio.calls == [_OPENING_ID]


@pytest.mark.asyncio
async def test_opening_events_replay_resolves_uuid_audio_ref_too(monkeypatch, maker):
    """재수신(`/turns/{id}/events`)은 `_relay_frames` 본문 루프를 탄다 — 첫 요청과 같은 `audioUrl` 이어야 한다."""
    member_id, character_id, room_id = await _seed_room(maker)
    async with maker() as db:
        admitted = await ChatStreamLedger.admit(
            db,
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=room_id,
            client_message_id="opening:uuid-replay",
            user_message="",
            operation_kind=StreamOperationKind.OPENING,
        )
        await ChatStreamLedger.bind_run(db, turn_id=admitted.turn.id, run_id="run-1")
        await db.commit()
        turn_id = admitted.turn.id

    upstream = _uuid_opening_upstream()
    _stub_opening_result(monkeypatch, upstream, mode="inline")
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "true")
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.example.test")
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", maker)
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    app.state.chat_stream_upstream = upstream
    app.state.chat_stream_capacity = StreamCapacity(limit=1)
    audio = _StubOpeningAudio(_OPENING_URL)
    app.state.opening_audio_resolver = audio
    app.dependency_overrides[get_stream_member_id] = lambda: 42
    try:
        replay = await _request(
            app, "GET", f"/api/v1/conversations/luna/turns/{turn_id}/events"
        )
    finally:
        get_settings.cache_clear()

    assert replay.status_code == 200
    assert replay.content.endswith(
        b'"openingAssetId":"' + _OPENING_ID.encode() + b'","audioUrl":"' + _OPENING_URL.encode() + b'"}\n\n'
    )
    assert audio.calls == [_OPENING_ID]


@pytest.mark.asyncio
async def test_retryable_opening_advances_and_persists_one_character_reference(
    monkeypatch, maker
):
    member_id, character_id, room_id = await _seed_room(maker)
    run_id = "run-opening-retry"
    async with maker() as db:
        admitted = await ChatStreamLedger.admit(
            db,
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=room_id,
            client_message_id=_opening_client_message_id(run_id),
            user_message="",
            operation_kind=StreamOperationKind.OPENING,
        )
        turn = admitted.turn
        turn.chat_svc_run_id = run_id
        turn.generation_job_id = "job-opening-1"
        turn.generation_attempt = 1
        turn.execution_mode = "worker"
        turn.status = "failed"
        turn.last_event_id = 2
        turn.terminal_event_id = 2
        turn.failure_code = "TEMP"
        turn.failure_retryable = True
        await db.commit()
        turn_id = turn.id

    upstream = _OpeningUpstream(
        [
            (
                b'id: 3\nevent: accepted\ndata: {"generationJobId":"job-opening-2",'
                b'"turnNo":0,"status":"accepted","attempt":2,'
                b'"executionMode":"worker"}\n\n'
            ),
            (
                b'id: 4\nevent: output_ready\ndata: {"generationJobId":"job-opening-2",'
                b'"turnNo":0,"attempt":2,"segments":['
                b'{"segmentId":"segment-2","text":"recovered opening"}],'
                b'"source":"generated"}\n\n'
            )
        ]
    )

    async def ensure_run(member_id, ledger_character_id, character_uid):  # noqa: ARG001
        return run_id

    async def generation_result(member_id, received_run_id, client_message_id):
        return 200, {
            "runId": received_run_id,
            "clientMessageId": client_message_id,
            "generationJobId": "job-opening-2",
            "turnNo": 0,
            "attempt": 2,
            "executionMode": "worker",
            "status": "ready",
            "userMessage": None,
            "terminal": {
                "eventId": 4,
                "eventType": "output_ready",
                "occurredAt": "2026-09-04T09:31:00Z",
                "data": {
                    "turnNo": 0,
                    "source": "generated",
                    "segments": [
                        {"segmentId": "segment-2", "text": "recovered opening"}
                    ],
                },
            },
        }

    monkeypatch.setenv("CHAT_STREAM_ENABLED", "true")
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", maker)
    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run", ensure_run)
    monkeypatch.setattr(
        conversation_stream.chat_svc, "generation_result", generation_result
    )
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    app.state.chat_stream_upstream = upstream
    app.state.chat_stream_capacity = StreamCapacity(limit=1)
    app.dependency_overrides[get_stream_member_id] = lambda: 42
    try:
        response = await _request(app, "POST", OPENING_PATH, json={})
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        rows = list(
            await db.scalars(
                select(ChattingHistory).where(
                    ChattingHistory.chat_stream_turn_id == turn_id
                )
            )
        )
    assert turn.status == "completed"
    assert turn.generation_attempt == 2
    assert [
        (row.sender_type, row.content, row.chat_segment_index) for row in rows
    ] == [("character", None, 0)]


@pytest.mark.asyncio
async def test_owned_opening_replay_seeds_identity_before_terminal_delivery(
    monkeypatch, maker
):
    """전달 워커가 아직 원장에 identity 를 묶기 전(attempt 0)의 재수신.

    준비된 오프닝은 `accepted` 가 없으므로 재수신 첫 프레임인 `output_ready` 가
    identity 를 세워야 한다. 이 경로가 막히면 첫 요청 직후 끊긴 앱은 영영 못 받는다.
    """
    member_id, character_id, room_id = await _seed_room(maker)
    async with maker() as db:
        admitted = await ChatStreamLedger.admit(
            db,
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=room_id,
            client_message_id="opening:unbound",
            user_message="",
            operation_kind=StreamOperationKind.OPENING,
        )
        await ChatStreamLedger.bind_run(
            db, turn_id=admitted.turn.id, run_id="run-unbound"
        )
        await db.commit()
        turn_id = admitted.turn.id

    upstream = _OpeningUpstream(
        [
            b'id: 2\nevent: output_ready\ndata: {"generationJobId":"job-1","turnNo":0,'
            b'"attempt":1,"segments":[{"segmentId":"segment-1","text":"replayed"}],'
            b'"source":"pinned"}\n\n'
        ]
    )
    _stub_opening_result(monkeypatch, upstream, mode="inline")
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "true")
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", maker)
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    app.state.chat_stream_upstream = upstream
    app.state.chat_stream_capacity = StreamCapacity(limit=1)
    app.dependency_overrides[get_stream_member_id] = lambda: 42
    try:
        replay = await _request(
            app,
            "GET",
            f"/api/v1/conversations/luna/turns/{turn_id}/events",
        )
    finally:
        get_settings.cache_clear()

    assert replay.status_code == 200
    assert b'"turnNo":0' in replay.content
    assert b'"source":"pinned"' in replay.content


@pytest.mark.asyncio
async def test_owned_opening_replay_works_after_ledger_identity_is_bound(
    monkeypatch, maker
):
    member_id, character_id, room_id = await _seed_room(maker)
    async with maker() as db:
        admitted = await ChatStreamLedger.admit(
            db,
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=room_id,
            client_message_id="opening:replay",
            user_message="",
            operation_kind=StreamOperationKind.OPENING,
        )
        await ChatStreamLedger.bind_run(
            db, turn_id=admitted.turn.id, run_id="run-replay"
        )
        admitted.turn.generation_job_id = "job-1"
        admitted.turn.generation_attempt = 1
        admitted.turn.execution_mode = GenerationExecutionMode.WORKER
        admitted.turn.status = "streaming"
        admitted.turn.last_event_id = 1
        await db.commit()
        turn_id = admitted.turn.id

    upstream = _OpeningUpstream(
        [
            b'id: 2\nevent: output_ready\ndata: {"generationJobId":"job-1","turnNo":0,'
            b'"attempt":1,"segments":[{"segmentId":"segment-1","text":"replayed"}],'
            b'"source":"fallback"}\n\n'
        ]
    )
    _stub_opening_result(monkeypatch, upstream, mode="worker")
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "true")
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", maker)
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    app.state.chat_stream_upstream = upstream
    app.state.chat_stream_capacity = StreamCapacity(limit=1)
    app.dependency_overrides[get_stream_member_id] = lambda: 42
    try:
        replay = await _request(
            app,
            "GET",
            f"/api/v1/conversations/luna/turns/{turn_id}/events",
            headers={"Last-Event-ID": "1"},
        )
    finally:
        get_settings.cache_clear()

    assert replay.status_code == 200
    assert b'"turnNo":0' in replay.content
    assert b'"source":"fallback"' in replay.content
