# Production Conversation SSE Backend Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an authenticated, character-oriented production SSE path that relays chat-svc output, persists terminal conversation history exactly once, and recovers unfinished turns without any client implementation.

**Architecture:** api-server records one lightweight `chat_stream_turn` ledger row per stable client message, directly relays and parses the initial chat-svc POST stream through one bounded lifespan-owned HTTPX client, and starts a retained GET recovery task only after downstream disconnect or process startup. Streaming generators carry immutable IDs rather than database sessions or ORM entities. chat-svc remains the durable event source; the platform database stores ownership, cursor, and terminal status but does not duplicate SSE payloads.

**Tech Stack:** Python 3.12, FastAPI, Starlette `StreamingResponse`, HTTPX async streaming, SQLAlchemy 2 asyncio, Alembic, PostgreSQL 16, SQLite/aiosqlite tests, pytest.

**Spec:** `docs/superpowers/specs/2026-08-27-production-conversation-sse-backend-design.md`

## Global Constraints

- Do not modify the iOS or any other client repository.
- Keep `POST /api/v1/conversations/{characterRef}/messages` and its 201 JSON behavior unchanged.
- Expose the production POST stream only when `CHAT_STREAM_ENABLED=true`; keep reconnect available for already-admitted turns during rollback.
- Require `get_required_member_id`; never use debug-member fallback on production stream routes.
- Never expose or log `X-RQC-Internal-Token`, private chat-svc URLs, message text, or `tts_client_id`.
- Relay chat-svc SSE raw bytes unchanged and preserve only the approved response headers.
- Treat chat-svc as the durable event source; do not persist draft or terminal payload bodies in api-server.
- Assume the current single api-server process deployment. Do not add Redis, queues, distributed leases, or replica coordination.
- Support 100 simultaneous downstream SSE streams per api-server process and reject the 101st immediately with `503 CHAT_STREAM_CAPACITY_EXCEEDED` and `Retry-After: 1`.
- Never hold an `AsyncSession`, ORM entity, or checked-out database connection for the lifetime of a `StreamingResponse`.
- Share one lifespan-owned bounded `httpx.AsyncClient`; closing a stream closes its response, not the shared client.
- Every operationally adjustable value must be represented by an environment-backed `Settings` field.
- Use TDD for every task and commit only the files owned by that task.
- Run all commands from `backend2/` unless a command explicitly says otherwise.

## Dependency Graph and Parallel Waves

```text
Task 0: shared contracts and settings
       |
       +--------------------+
       v                    v
Task 1: ledger        Task 2: transport          Wave 1, parallel
       |                    |
       +----------+---------+
                  |
       +----------+---------+
       v                    v
Task 3: persistence  Task 4: recovery            Wave 2, parallel
       |                    |
       +----------+---------+
                  |
       +----------+---------+
       v                    v
Task 5: API routes   Task 6: lifecycle/docs      Wave 3, parallel
       |                    |
       +----------+---------+
                  v
Task 7: integration and full verification        Wave 4
```

Each parallel task must run in its own worktree. Merge a complete wave before creating worktrees
for the next wave so every worker starts from the same dependency baseline.

---

### Task 0: Shared Stream Contracts and Environment Settings

**Lane:** Foundation, sequential.

**Files:**
- Create: `app/services/chat_stream/__init__.py`
- Create: `app/services/chat_stream/types.py`
- Modify: `app/config.py`
- Test: `tests/test_chat_stream_config.py`

**Interfaces:**
- Consumes: Existing `Settings` and Pydantic environment loading.
- Produces: `StreamTurnStatus`, `ParsedSSEFrame`, `TERMINAL_STREAM_EVENTS`, and nine exact environment-backed settings used by every later task.

- [ ] **Step 1: Write failing settings and contract tests**

```python
from app.config import Settings
from app.services.chat_stream.types import ParsedSSEFrame, StreamTurnStatus


def test_chat_stream_environment_defaults():
    settings = Settings(_env_file=None)
    assert settings.chat_stream_enabled is False
    assert settings.chat_stream_recovery_timeout_seconds == 180.0
    assert settings.chat_stream_recovery_retry_seconds == 1.0
    assert settings.chat_stream_max_frame_bytes == 262_144
    assert settings.chat_stream_shutdown_grace_seconds == 5.0
    assert settings.chat_stream_max_concurrent_streams == 100
    assert settings.chat_stream_max_concurrent_recoveries == 20
    assert settings.chat_stream_http_max_connections == 120
    assert settings.chat_stream_http_max_keepalive_connections == 20


def test_stream_contract_types_are_stable():
    frame = ParsedSSEFrame(
        raw=b'id: 3\nevent: accepted\ndata: {"generationJobId":"g1"}\n\n',
        event="accepted",
        event_id=3,
        data={"generationJobId": "g1"},
    )
    assert frame.event_id == 3
    assert StreamTurnStatus.STREAMING.value == "streaming"
```

- [ ] **Step 2: Run the focused test and confirm the missing imports fail**

Run: `uv run pytest -q tests/test_chat_stream_config.py`

Expected: collection fails because `app.services.chat_stream.types` does not exist.

- [ ] **Step 3: Add the immutable shared types**

```python
from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class StreamTurnStatus(StrEnum):
    PENDING = "pending"
    STREAMING = "streaming"
    COMPLETED = "completed"
    FAILED = "failed"


TERMINAL_STREAM_EVENTS = frozenset({"output_ready", "failed"})


@dataclass(frozen=True, slots=True)
class ParsedSSEFrame:
    raw: bytes
    event: str | None
    event_id: int | None
    data: dict[str, Any] | None
```

- [ ] **Step 4: Add exact `Settings` fields and positive-value validation**

Add these fields beside the existing chat-svc settings:

```python
chat_stream_enabled: bool = False
chat_stream_recovery_timeout_seconds: float = 180.0
chat_stream_recovery_retry_seconds: float = 1.0
chat_stream_max_frame_bytes: int = 262_144
chat_stream_shutdown_grace_seconds: float = 5.0
chat_stream_max_concurrent_streams: int = 100
chat_stream_max_concurrent_recoveries: int = 20
chat_stream_http_max_connections: int = 120
chat_stream_http_max_keepalive_connections: int = 20
```

Extend `validate_security_settings()` so each timeout/size must be greater than zero in both debug
and production. Require keepalive connections to be less than or equal to total connections and
total connections to be at least the sum of downstream and recovery limits. Perform this
validation before the existing early `if self.debug: return self`.

- [ ] **Step 5: Verify environment overrides and invalid values**

Add tests using `monkeypatch.setenv()` and assert that `CHAT_STREAM_ENABLED=true` and numeric values
override defaults. Assert zero and negative values, keepalive greater than total connections, and
total connections smaller than downstream plus recovery limits raise `ValidationError`.

Run: `uv run pytest -q tests/test_chat_stream_config.py`

Expected: all tests pass.

- [ ] **Step 6: Commit the foundation contract**

```bash
git add app/config.py app/services/chat_stream/__init__.py \
  app/services/chat_stream/types.py tests/test_chat_stream_config.py
git commit -m "feat: define production chat stream contracts"
```

---

### Task 1: Durable Stream Turn Ledger

**Lane:** Wave 1, Ledger agent. This task owns all listed files exclusively.

**Files:**
- Create: `alembic/versions/029_chat_stream_turn.py`
- Create: `app/models/chatting/chat_stream_turn.py`
- Create: `app/services/chat_stream/ledger.py`
- Modify: `app/models/chatting/__init__.py`
- Modify: `app/models/__init__.py`
- Test: `tests/test_chat_stream_ledger.py`

**Interfaces:**
- Consumes: `StreamTurnStatus` from Task 0, `AsyncSession`, existing `ChattingRoom`, `Character`, and `Member` tables.
- Produces: `ChatStreamTurn`, `AdmitTurnResult`, and `ChatStreamLedger` methods `admit`, `bind_run`, `owned`, `advance`, `unfinished`, `lock_terminal`, and `mark_terminal`.

- [ ] **Step 1: Write the model and migration invariant tests**

Create a SQLite fixture using the existing `@compiles(BigInteger, "sqlite")` pattern and
`Base.metadata.create_all`. Add tests that assert:

```python
result = await ChatStreamLedger.admit(
    db,
    member_id=member.id,
    character_id=character.id,
    chatting_room_id=room.id,
    client_message_id="m-1",
    user_message="안녕",
)
assert result.created is True
assert result.turn.status == StreamTurnStatus.PENDING

replay = await ChatStreamLedger.admit(
    db,
    member_id=member.id,
    character_id=character.id,
    chatting_room_id=room.id,
    client_message_id="m-1",
    user_message="안녕",
)
assert replay.created is False
assert replay.turn.id == result.turn.id
```

Also assert that reusing `m-1` with another normalized message raises
`ClientMessageIdReused`, ownership lookup hides another member's row, cursor updates are monotonic,
and `unfinished()` returns only `pending` and `streaming` rows.

- [ ] **Step 2: Run the ledger test and confirm it fails before implementation**

Run: `uv run pytest -q tests/test_chat_stream_ledger.py`

Expected: collection fails because `ChatStreamTurn` and `ChatStreamLedger` do not exist.

- [ ] **Step 3: Add migration `029_chat_stream_turn`**

Create the table with the exact columns and constraints from the spec. Use `String(36)` for `id`,
`BigInteger` foreign keys, `Text` for `user_message`, timezone-aware timestamps, and these names:

```python
sa.UniqueConstraint(
    "member_id", "client_message_id", name="uq_chat_stream_turn_member_client_message"
)
sa.CheckConstraint(
    "status IN ('pending','streaming','completed','failed')",
    name="ck_chat_stream_turn_status",
)
```

Create indexes `ix_chat_stream_turn_status` and
`ix_chat_stream_turn_member_character_created`. Set `down_revision = "028_chat_character_id"`.

- [ ] **Step 4: Implement the ORM model and exports**

Use a UUID string generated with `uuid.uuid4()` and server/default timestamps. Keep the model
focused; do not add relationship backrefs to Member, Character, or ChattingRoom.

- [ ] **Step 5: Implement admission and ownership methods**

```python
@dataclass(frozen=True, slots=True)
class AdmitTurnResult:
    turn: ChatStreamTurn
    created: bool


class ClientMessageIdReused(ValueError):
    pass


class ChatStreamLedger:
    @staticmethod
    async def admit(
        db: AsyncSession,
        *,
        member_id: int,
        character_id: int,
        chatting_room_id: int,
        client_message_id: str,
        user_message: str,
    ) -> AdmitTurnResult:
        normalized_id = client_message_id.strip()
        normalized_message = user_message.strip()
        existing = await db.scalar(
            select(ChatStreamTurn).where(
                ChatStreamTurn.member_id == member_id,
                ChatStreamTurn.client_message_id == normalized_id,
            )
        )
        if existing is not None:
            if (
                existing.character_id != character_id
                or existing.chatting_room_id != chatting_room_id
                or existing.user_message != normalized_message
            ):
                raise ClientMessageIdReused(normalized_id)
            return AdmitTurnResult(existing, False)
        turn = ChatStreamTurn(
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=chatting_room_id,
            client_message_id=normalized_id,
            user_message=normalized_message,
            status=StreamTurnStatus.PENDING,
        )
        db.add(turn)
        await db.flush()
        return AdmitTurnResult(turn, True)

    @staticmethod
    async def owned(
        db: AsyncSession, *, turn_id: str, member_id: int, character_id: int
    ) -> ChatStreamTurn | None:
        return await db.scalar(
            select(ChatStreamTurn).where(
                ChatStreamTurn.id == turn_id,
                ChatStreamTurn.member_id == member_id,
                ChatStreamTurn.character_id == character_id,
            )
        )
```

Normalize `client_message_id` and `user_message` with `.strip()`. On an existing key, compare
member, character, room, and normalized message before returning the existing row.

- [ ] **Step 6: Implement state and cursor methods**

```text
async def bind_run(db, *, turn_id: str, run_id: str) -> ChatStreamTurn
async def advance(
    db, *, turn_id: str, event_id: int, generation_job_id: str | None = None
) -> ChatStreamTurn
async def unfinished(db) -> list[ChatStreamTurn]
async def lock_terminal(db, *, turn_id: str) -> ChatStreamTurn | None
async def mark_terminal(
    db, *, turn: ChatStreamTurn, event_id: int, status: StreamTurnStatus
) -> bool
```

`advance` uses `max(current, incoming)` semantics. `mark_terminal` returns `False` when the row is
already terminal at an equal or newer event ID and never moves a terminal row backward.

- [ ] **Step 7: Run model, migration, and ledger tests**

Run: `uv run pytest -q tests/test_chat_stream_ledger.py tests/test_character_ledger.py`

Expected: all tests pass.

- [ ] **Step 8: Commit the ledger lane**

```bash
git add alembic/versions/029_chat_stream_turn.py \
  app/models/chatting/chat_stream_turn.py app/models/chatting/__init__.py \
  app/models/__init__.py app/services/chat_stream/ledger.py \
  tests/test_chat_stream_ledger.py
git commit -m "feat: add durable chat stream turn ledger"
```

---

### Task 2: Shared SSE Decoder and chat-svc Upstream Client

**Lane:** Wave 1, Transport agent. This task owns all listed files exclusively.

**Files:**
- Create: `app/services/chat_stream/sse.py`
- Create: `app/services/chat_stream/upstream.py`
- Create: `app/services/chat_stream/capacity.py`
- Test: `tests/test_chat_stream_sse.py`
- Test: `tests/test_chat_stream_upstream.py`
- Test: `tests/test_chat_stream_capacity.py`

**Interfaces:**
- Consumes: `ParsedSSEFrame` and environment settings from Task 0.
- Produces: `SSEDecoder`, `iter_sse_frames`, `ManagedUpstream`, `ManagedStreamingResponse`,
  `raw_proxy_response`, `ChatSvcUpstream`, `StreamCapacity`, `StreamLease`, and
  `safe_response_headers`.

- [ ] **Step 1: Write failing fragmented-frame tests**

Test a frame split inside the UTF-8 bytes for `안녕`, multiple frames in one chunk, CRLF input,
comment keepalives, an absent `event`, non-numeric IDs, invalid JSON data, EOF with an incomplete
frame, and an oversized frame.

```python
decoder = SSEDecoder(max_frame_bytes=262_144)
assert decoder.feed(b"id: 4\nevent: draft_delta\ndata: {\"text\":\"") == ()
frames = decoder.feed("안녕\"}\n\n".encode())
assert frames[0].raw.endswith(b"\n\n")
assert frames[0].event == "draft_delta"
assert frames[0].event_id == 4
assert frames[0].data == {"text": "안녕"}
```

- [ ] **Step 2: Run decoder tests and confirm the missing module failure**

Run: `uv run pytest -q tests/test_chat_stream_sse.py`

Expected: collection fails because `app.services.chat_stream.sse` does not exist.

- [ ] **Step 3: Implement byte-oriented frame extraction**

Buffer bytes until `\n\n` or `\r\n\r\n`, enforce the configured frame limit before decoding,
normalize line endings only for field parsing, and preserve the original frame bytes in `raw`.
Ignore unknown SSE fields. Concatenate multiple `data:` lines with `\n`. Set `data=None` when JSON
decoding fails so raw relay remains possible.

- [ ] **Step 4: Write failing upstream request and cleanup tests**

Use `httpx.MockTransport` to assert that POST sends `Accept`, `Content-Type`, trusted user ID,
internal token, and the exact JSON aliases. Assert GET forwards numeric `Last-Event-ID`. Assert
reserved run ID characters remain in one URL segment and `ManagedUpstream.aclose()` closes the
response without closing the injected shared client.

- [ ] **Step 5: Implement the upstream client**

```python
@dataclass(slots=True)
class ManagedUpstream:
    response: httpx.Response

    async def aclose(self) -> None:
        await self.response.aclose()


class ChatSvcUpstream:
    """Uses one injected lifespan-owned client for trusted chat-svc streams."""

    def __init__(self, client: httpx.AsyncClient, settings: Settings):
        self._client = client
        self._settings = settings
```

Implement these exact public method signatures on `ChatSvcUpstream`:

```text
async def open_message(
    self,
    *,
    member_id: int,
    run_id: str,
    user_message: str,
    client_message_id: str,
    tts_client_id: str | None,
) -> ManagedUpstream

async def open_events(
    self, *, member_id: int, run_id: str, last_event_id: int
) -> ManagedUpstream
```

Create the shared client in Task 6 with `httpx.Limits(max_connections=120,
max_keepalive_connections=20)` sourced from settings. Use
`httpx.Timeout(settings.chat_svc_turn_timeout_seconds, read=None)` on that client. Translate
connection and pool-timeout failures to a focused `ChatStreamUnavailable` exception. Do not log
request bodies or trusted headers.

- [ ] **Step 6: Implement the approved response-header filter**

`safe_response_headers()` returns only `Content-Type`, `Content-Encoding`, `Cache-Control`,
`X-Accel-Buffering`, and `X-Request-Id`. It never copies internal tokens, transfer encoding, or
content length. Add `ManagedStreamingResponse` and `raw_proxy_response(upstream, *,
extra_headers=None)` by moving the proven try/finally cleanup pattern from `dev_chat.py` into this
shared module. Let `ManagedStreamingResponse` accept optional idempotent asynchronous close
callbacks so API error relays can release a `StreamLease` together with the upstream response.
Test disconnect before first body iteration as well as normal completion.

- [ ] **Step 7: Write and implement the process-local capacity guard**

Test an injected limit of two by acquiring two leases, asserting the third raises
`ChatStreamCapacityExceeded`, releasing one lease, and acquiring again. Run 100 concurrent lease
holders with `asyncio.gather()` and assert `active == 100` while held and `active == 0` after every
lease is closed. Return an explicit lease so the route can acquire capacity before returning HTTP
200 and close it from the response generator's `finally`; guard the counter with `asyncio.Lock`
and never queue callers when capacity is exhausted. `StreamLease.aclose()` must be idempotent.

```python
class StreamLease:
    def __init__(self, capacity: "StreamCapacity"):
        self._capacity = capacity
        self._released = False
        self._close_lock = asyncio.Lock()

    async def aclose(self) -> None:
        async with self._close_lock:
            if self._released:
                return
            self._released = True
            await self._capacity._release()


class StreamCapacity:
    def __init__(self, limit: int):
        self._limit = limit
        self._active = 0
        self._lock = asyncio.Lock()

    async def acquire(self) -> StreamLease:
        async with self._lock:
            if self._active >= self._limit:
                raise ChatStreamCapacityExceeded
            self._active += 1
        return StreamLease(self)

    async def _release(self) -> None:
        async with self._lock:
            if self._active <= 0:
                raise RuntimeError("stream capacity released below zero")
            self._active -= 1

    @property
    def active(self) -> int:
        return self._active
```

- [ ] **Step 8: Run transport, capacity, and existing dev proxy tests**

Run: `uv run pytest -q tests/test_chat_stream_sse.py tests/test_chat_stream_upstream.py tests/test_chat_stream_capacity.py tests/test_dev_chat_stream.py`

Expected: all tests pass without changing `dev_chat.py` in this lane.

- [ ] **Step 9: Commit the transport lane**

```bash
git add app/services/chat_stream/sse.py app/services/chat_stream/upstream.py \
  app/services/chat_stream/capacity.py tests/test_chat_stream_sse.py \
  tests/test_chat_stream_upstream.py tests/test_chat_stream_capacity.py
git commit -m "feat: add reusable chat SSE transport"
```

---

### Task 3: Exactly-once Terminal Conversation Persistence

**Lane:** Wave 2, Persistence agent. Start after Tasks 1 and 2 are merged.

**Files:**
- Create: `app/services/chat_stream/persistence.py`
- Test: `tests/test_chat_stream_persistence.py`

**Interfaces:**
- Consumes: `ParsedSSEFrame`, `StreamTurnStatus`, `ChatStreamLedger`, `ChatStreamTurn`, existing `ChattingHistory` and `ChattingRoom`.
- Produces: `apply_stream_frame(session_factory, turn_id, frame) -> bool`, where the return value is `True` only for a terminal frame.

- [ ] **Step 1: Write failing accepted and cursor tests**

Build a pending ledger turn, apply an `accepted` frame with durable ID 1, and assert status becomes
`streaming`, `generation_job_id` is stored, no history rows exist, and `last_event_id` is 1. Apply a
draft frame without an ID and assert no database write occurs.

- [ ] **Step 2: Write failing `output_ready` transaction tests**

```python
terminal = ParsedSSEFrame(
    raw=(
        b'id: 8\nevent: output_ready\ndata: '
        b'{"generationJobId":"g-1","segments":'
        b'[{"segmentId":"s1","text":"hello"}]}\n\n'
    ),
    event="output_ready",
    event_id=8,
    data={
        "generationJobId": "g-1",
        "segments": [
            {"segmentId": "s1", "text": "반가워요."},
            {"segmentId": "s2", "text": "오늘 어땠어요?"},
        ],
    },
)
assert await apply_stream_frame(maker, turn.id, terminal) is True
```

Assert one user row and two character rows are inserted in segment order, the room points at the
second character row, and the turn is completed at event ID 8. Apply the frame again and assert
row counts do not change.

- [ ] **Step 3: Write failing `failed` and malformed-terminal tests**

Assert `failed` marks the turn failed without inserting history. Assert missing, empty, non-list,
or blank `segments[].text` marks the platform turn failed and raises `InvalidTerminalEvent` so the
caller can log a bounded code without logging payload contents.

- [ ] **Step 4: Run focused tests and confirm implementation is absent**

Run: `uv run pytest -q tests/test_chat_stream_persistence.py`

Expected: collection fails because `persistence.py` does not exist.

- [ ] **Step 5: Implement frame classification and durable cursor updates**

```python
async def apply_stream_frame(
    session_factory: async_sessionmaker[AsyncSession],
    turn_id: str,
    frame: ParsedSSEFrame,
) -> bool:
    if frame.event_id is None and frame.event not in TERMINAL_STREAM_EVENTS:
        return False
    async with session_factory() as db:
        if frame.event_id is None:
            await _mark_invalid_terminal(db, turn_id=turn_id)
            await db.commit()
            raise InvalidTerminalEvent("TERMINAL_EVENT_ID_REQUIRED")
        if frame.event == "output_ready":
            return await _persist_output_ready(db, turn_id=turn_id, frame=frame)
        if frame.event == "failed":
            return await _persist_failed(db, turn_id=turn_id, frame=frame)
        generation_job_id = (
            str(frame.data["generationJobId"])
            if frame.event == "accepted"
            and frame.data is not None
            and "generationJobId" in frame.data
            else None
        )
        await ChatStreamLedger.advance(
            db,
            turn_id=turn_id,
            event_id=frame.event_id,
            generation_job_id=generation_job_id,
        )
        await db.commit()
        return False
```

Do not persist raw frame bytes or payload JSON. Only read `generationJobId` and terminal
`segments[].text`.

- [ ] **Step 6: Implement terminal history persistence under a locked turn row**

Lock the turn through `ChatStreamLedger.lock_terminal`. Insert the stored `turn.user_message`
before character segments. Set `ChattingRoom.last_chatting_id` to the final character row. Call
`mark_terminal` and commit once. Roll back the entire transaction on any insert or validation
failure.

- [ ] **Step 7: Run focused and existing conversation tests**

Run: `uv run pytest -q tests/test_chat_stream_persistence.py tests/test_chat_svc.py`

Expected: all tests pass.

- [ ] **Step 8: Commit the persistence lane**

```bash
git add app/services/chat_stream/persistence.py tests/test_chat_stream_persistence.py
git commit -m "feat: persist streamed chat turns exactly once"
```

---

### Task 4: Retained Disconnect and Startup Recovery

**Lane:** Wave 2, Recovery agent. Start after Tasks 1 and 2 are merged; run in parallel with Task 3.

**Files:**
- Create: `app/services/chat_stream/recovery.py`
- Test: `tests/test_chat_stream_recovery.py`

**Interfaces:**
- Consumes: `ChatStreamLedger`, `ChatSvcUpstream`, `iter_sse_frames`, settings, and an injected `FrameHandler = Callable[[str, ParsedSSEFrame], Awaitable[bool]]`.
- Produces: `ChatStreamRecovery.schedule(turn_id)`, `start_unfinished()`, `shutdown()`,
  and `active_turn_ids`. Task 6 creates exactly one instance in application lifespan.

- [ ] **Step 1: Write failing task-retention and deduplication tests**

Instantiate recovery with fake ledger lookup, fake upstream, and a fake frame handler. Schedule the
same turn twice and assert one task is retained. Feed a terminal event and assert the task removes
itself from `active_turn_ids`.

- [ ] **Step 2: Write failing streaming-turn recovery tests**

For a turn with `run_id`, `generation_job_id`, and `last_event_id=4`, assert recovery opens GET
events with cursor 4 and passes every parsed frame to the handler until it returns `True`.

- [ ] **Step 3: Write failing pending-turn recovery tests**

For a turn with `run_id` but no `generation_job_id`, assert recovery repeats POST using the stored
message and `client_message_id`, with `tts_client_id=None`. This is safe because chat-svc replays
the existing job for the same run and client message ID.

- [ ] **Step 4: Write failing timeout, retry, and shutdown tests**

Use short injected settings to assert temporary `ChatStreamUnavailable` retries after the
configured delay, one attempt is bounded by the configured timeout, and shutdown waits only for
the configured grace period before cancelling retained tasks.

Schedule 25 different turns with an injected recovery limit of 20. Hold all upstream responses
open and assert exactly 20 recovery coroutines enter upstream I/O; after one finishes, assert one
waiting turn begins. This bound is only for retained recovery work and does not serialize turns
that already hold a slot.

- [ ] **Step 5: Run focused tests and confirm the module is absent**

Run: `uv run pytest -q tests/test_chat_stream_recovery.py`

Expected: collection fails because `recovery.py` does not exist.

- [ ] **Step 6: Implement the injected recovery registry**

```python
FrameHandler = Callable[[str, ParsedSSEFrame], Awaitable[bool]]


class ChatStreamRecovery:
    def __init__(
        self,
        *,
        session_factory,
        upstream: ChatSvcUpstream,
        frame_handler: FrameHandler,
        settings_factory=get_settings,
    ):
        self._session_factory = session_factory
        self._upstream = upstream
        self._frame_handler = frame_handler
        self._settings_factory = settings_factory
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._recovery_slots = asyncio.Semaphore(
            settings_factory().chat_stream_max_concurrent_recoveries
        )
```

Implement these exact additional public signatures:

```text
@property
def active_turn_ids(self) -> frozenset[str]

def schedule(self, turn_id: str) -> None

async def start_unfinished(self) -> None

async def shutdown(self) -> None
```

Keep strong references in `dict[str, asyncio.Task[None]]`. The done callback removes only the task
instance it registered so a newer task cannot be removed by an older callback.

- [ ] **Step 7: Implement recovery stream selection and bounded retries**

Acquire one recovery slot before opening upstream, then load a fresh ledger row for each attempt.
Return immediately for terminal status. Use POST only for pending rows with no generation job;
otherwise use GET from `last_event_id`. Always close the managed upstream and release the slot in
`finally`. Log identifiers and bounded error codes, never messages or tokens. The semaphore is
per recovery singleton, not per member, so different members can recover concurrently up to the
configured bound.

- [ ] **Step 8: Run recovery and ledger tests**

Run: `uv run pytest -q tests/test_chat_stream_recovery.py tests/test_chat_stream_ledger.py`

Expected: all tests pass.

- [ ] **Step 9: Commit the recovery lane**

```bash
git add app/services/chat_stream/recovery.py tests/test_chat_stream_recovery.py
git commit -m "feat: recover unfinished chat streams"
```

---

### Task 5: Authenticated Production Conversation Stream Routes

**Lane:** Wave 3, API agent. Start after Tasks 1 through 4 are merged.

**Files:**
- Create: `app/api/schemas/chat_stream.py`
- Create: `app/api/routes/conversation_stream.py`
- Create: `app/services/chat_stream/context.py`
- Modify: `app/api/router.py`
- Modify: `app/main.py` only for CORS `X-Chat-Turn-Id` exposure; do not edit lifespan in this task.
- Test: `tests/test_conversation_stream_api.py`

**Interfaces:**
- Consumes: ledger admission/ownership, the lifespan-owned upstream client and `StreamCapacity`,
  `apply_stream_frame`, recovery `schedule`, existing `chat_svc.ensure_run`,
  `get_required_member_id`, and `AsyncSessionLocal`.
- Produces: production POST and reconnect GET routes plus `resolve_stream_context`.

- [ ] **Step 1: Write failing request validation and feature-flag tests**

Define POST body fields `message`, `client_message_id`, optional `stage`, and optional
`tts_client_id`. Assert whitespace is trimmed, message max length is 4,000, IDs are 1 to 128, and
POST returns 404 when `CHAT_STREAM_ENABLED=false`. Assert missing authorization returns 401 before
character or upstream lookup.

- [ ] **Step 2: Write failing context and ownership tests**

Assert numeric ID and handle both resolve a character and room, a missing character returns 404,
a non-delegated character returns `409 CHAT_STREAM_NOT_AVAILABLE`, and reconnect returns 404 for a
turn owned by another member or character.

- [ ] **Step 3: Write failing successful POST relay test**

Mock `ensure_run` and upstream to return accepted, draft, and output-ready frames. Assert:

```python
assert response.status_code == 200
assert response.headers["content-type"].startswith("text/event-stream")
assert response.headers["x-chat-turn-id"] == admitted_turn_id
assert response.content == b"".join(upstream_frames)
```

Assert the route passes stable `client_message_id`, trusted member ID, normalized message, and
optional TTS ID upstream, and calls `apply_stream_frame` for each parsed frame.

Instrument the session factory and hold the first upstream frame behind an `asyncio.Event`. Assert
all admission and run-binding sessions have exited while the response is still open. Repeat for
reconnect ownership lookup. Fail the test if a route-scoped `get_db` dependency is introduced.

- [ ] **Step 4: Write failing disconnect and reconnect tests**

Invoke the `StreamingResponse` as ASGI with a downstream disconnect. Assert upstream closes and
`recovery.schedule(turn_id)` is called only when no terminal frame was processed. For GET, assert
the supplied numeric `Last-Event-ID` is forwarded and missing cursor becomes zero.

- [ ] **Step 5: Write failing upstream error preservation tests**

Assert 409 JSON, gzip content encoding, `X-Request-Id`, and safe body bytes are preserved before a
200 stream starts. Assert internal tokens and private URLs are absent. Assert connect failure
returns `502 CHAT_STREAM_UNAVAILABLE`.

Fill every injected capacity slot before calling POST and GET. Assert both return
`503 CHAT_STREAM_CAPACITY_EXCEEDED`, include `Retry-After: 1`, and never call chat-svc. Assert an
upstream open failure releases its slot for the next request. For a non-200 upstream response,
assert the managed error response releases both the upstream response and capacity lease after its
body finishes or the downstream disconnects.

- [ ] **Step 6: Run API tests and confirm routes are absent**

Run: `uv run pytest -q tests/test_conversation_stream_api.py`

Expected: route requests return 404 or collection fails because new schema modules are absent.

- [ ] **Step 7: Implement stream context resolution**

```python
@dataclass(frozen=True, slots=True)
class StreamContext:
    character_id: int
    character_handle: str
    chat_character_id: str
    chatting_room_id: int


async def resolve_stream_context(
    db: AsyncSession, *, member_id: int, character_ref: str
) -> StreamContext:
    if character_ref.isdigit():
        character = await db.get(Character, int(character_ref))
    else:
        character = await db.scalar(
            select(Character).where(Character.handle == character_ref)
        )
    if character is None or not character.handle:
        raise HTTPException(status_code=404, detail="캐릭터를 찾을 수 없습니다.")
    if character.chat_character_id is None:
        raise ChatStreamNotAvailable(character.id)
    room = await get_or_create_stream_room(
        db, member_id=member_id, character_id=character.id
    )
    await db.flush()
    return StreamContext(
        character_id=character.id,
        character_handle=character.handle,
        chat_character_id=character.chat_character_id,
        chatting_room_id=room.id,
    )
```

Follow the existing `_resolve_character` and `_get_or_create_room` semantics without changing the
synchronous service in this task. Return only immutable scalar values; no ORM object may escape
the session scope.

- [ ] **Step 8: Implement POST admission and direct relay**

Open a short `AsyncSessionLocal()` scope to resolve context and admit or reuse the ledger turn,
commit, copy out scalar IDs, and close the session. Call `ensure_run` with no database session
open. Open a second short session to bind and commit the run, then close it. Acquire a
`StreamLease` before opening upstream so capacity errors remain pre-stream responses. For a
successful upstream response, return `StreamingResponse` whose generator iterates
`iter_sse_frames`, calls `apply_stream_frame(AsyncSessionLocal, turn_id, frame)`, yields
`frame.raw`, tracks terminal state, and schedules recovery on nonterminal disconnect. Always close
the upstream response and capacity lease in `finally`; release the lease immediately on every
pre-response exception.

- [ ] **Step 9: Implement reconnect GET and safe cursor parsing**

Authenticate ownership in one short `AsyncSessionLocal()` scope, copy the run and turn IDs, close
the session, reject non-numeric or negative cursors with 400, acquire capacity, open upstream GET,
and use the same relay generator. Reconnect remains available when `chat_stream_enabled` is false.

- [ ] **Step 10: Register routes and expose the public turn header**

Include `conversation_stream.router` in `app/api/router.py`. Add `X-Chat-Turn-Id` beside
`X-Request-Id` in CORS `expose_headers`; keep `Last-Event-ID` in allowed headers.

- [ ] **Step 11: Run API, auth, and legacy tests**

Run: `uv run pytest -q tests/test_conversation_stream_api.py tests/test_dev_chat_stream.py tests/test_chat_svc.py`

Expected: all tests pass and the existing JSON route behavior remains unchanged.

- [ ] **Step 12: Commit the API lane**

```bash
git add app/api/schemas/chat_stream.py app/api/routes/conversation_stream.py \
  app/services/chat_stream/context.py app/api/router.py app/main.py \
  tests/test_conversation_stream_api.py
git commit -m "feat: expose production conversation SSE routes"
```

---

### Task 6: Lifespan Wiring, Dev Proxy Reuse, and Operations Documentation

**Lane:** Wave 3, Lifecycle agent. Start after Tasks 1 through 4 are merged; run in parallel with Task 5. This task must not edit `app/api/router.py` or CORS code.

**Files:**
- Modify: `app/main.py` lifespan section only
- Modify: `app/api/routes/dev_chat.py`
- Modify: `.env.example`
- Modify: `docker-compose.yml`
- Modify: `README.md`
- Test: `tests/test_chat_stream_lifespan.py`
- Test: `tests/test_dev_chat_stream.py`

**Interfaces:**
- Consumes: `ChatStreamRecovery`, `apply_stream_frame`, `ChatSvcUpstream`, `AsyncSessionLocal`, and settings.
- Produces: one application-owned HTTPX client, upstream adapter, capacity guard, recovery
  instance, startup scan, graceful shutdown, and documented environment variables.

- [ ] **Step 1: Write failing lifespan tests**

Inject a fake recovery instance and assert `start_unfinished()` runs once on application startup,
`shutdown()` runs before `engine.dispose()`, and a startup recovery failure is logged without
preventing the API from serving health checks.

Assert lifespan constructs one `httpx.AsyncClient` with settings-backed total and keepalive limits,
stores upstream, capacity, and recovery objects on `app.state`, shares that upstream between routes
and recovery, and closes the client after recovery shutdown but before engine disposal.

- [ ] **Step 2: Run the lifespan test and confirm missing wiring**

Run: `uv run pytest -q tests/test_chat_stream_lifespan.py`

Expected: assertions fail because lifespan does not invoke recovery.

- [ ] **Step 3: Create and wire shared streaming resources**

In lifespan, construct one `httpx.AsyncClient` with `httpx.Limits` from
`chat_stream_http_max_connections` and `chat_stream_http_max_keepalive_connections`; construct one
`ChatSvcUpstream`, `StreamCapacity`, and `ChatStreamRecovery` from it. Store the latter three as
`app.state.chat_stream_upstream`, `app.state.chat_stream_capacity`, and
`app.state.chat_stream_recovery`. Build recovery with `AsyncSessionLocal` and
`apply_stream_frame`. Attempt startup recovery after logging setup. On shutdown, stop recovery,
close the shared HTTP client, and only then dispose the database engine. Lifespan owns the shared
client; individual routes and recovery tasks must never close it.

- [ ] **Step 4: Refactor the dev proxy onto shared upstream cleanup and header filtering**

Replace duplicate URL/header/client lifecycle helpers in `dev_chat.py` with `ChatSvcUpstream` and
`safe_response_headers` while preserving both dev route paths, DEBUG hiding, raw bytes, error
status, gzip behavior, and current tests. Resolve the shared upstream from `Request.app.state` so
the diagnostic route does not create a client per stream.

- [ ] **Step 5: Document every environment-backed setting**

Add these exact entries to `.env.example` and the README:

```dotenv
CHAT_STREAM_ENABLED=false
CHAT_STREAM_RECOVERY_TIMEOUT_SECONDS=180
CHAT_STREAM_RECOVERY_RETRY_SECONDS=1.0
CHAT_STREAM_MAX_FRAME_BYTES=262144
CHAT_STREAM_SHUTDOWN_GRACE_SECONDS=5
CHAT_STREAM_MAX_CONCURRENT_STREAMS=100
CHAT_STREAM_MAX_CONCURRENT_RECOVERIES=20
CHAT_STREAM_HTTP_MAX_CONNECTIONS=120
CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS=20
```

Explain that proxy buffering and response transformation must be disabled, active reads are
unbounded, the capacity values apply per api-server process, the 120 HTTP connections reserve 100
for downstream streams and 20 for recovery, and rollback disables POST admission but leaves
reconnect/recovery enabled.

- [ ] **Step 6: Add compose defaults without enabling production admission**

Add the same variables under the API service environment, retaining `CHAT_STREAM_ENABLED=false`.

- [ ] **Step 7: Run lifecycle and dev proxy regression tests**

Run: `uv run pytest -q tests/test_chat_stream_lifespan.py tests/test_dev_chat_stream.py`

Expected: all tests pass.

- [ ] **Step 8: Commit the lifecycle lane**

```bash
git add app/main.py app/api/routes/dev_chat.py .env.example docker-compose.yml README.md \
  tests/test_chat_stream_lifespan.py tests/test_dev_chat_stream.py
git commit -m "feat: wire chat stream recovery lifecycle"
```

---

### Task 7: End-to-end Integration, Conflict Resolution, and Final Verification

**Lane:** Wave 4, integration owner. Start only after Tasks 5 and 6 are merged.

**Files:**
- Create: `tests/test_conversation_stream_integration.py`
- Create: `tests/test_conversation_stream_concurrency.py`
- Modify: `app/main.py` only to reconcile Task 5 CORS and Task 6 lifespan changes
- Modify: other files only when a failing integration test proves an interface mismatch

**Interfaces:**
- Consumes: every interface from Tasks 0 through 6.
- Produces: one verified backend flow and a clean full test suite.

- [ ] **Step 1: Resolve the intentional `app/main.py` merge overlap**

Keep both changes: CORS exposes `X-Chat-Turn-Id`, and lifespan starts/stops recovery around engine
disposal. Run `git diff --check` immediately after resolving.

- [ ] **Step 2: Write an end-to-end fake chat-svc success test**

Create a real FastAPI app with an in-memory platform database dependency override and
`httpx.MockTransport` upstream. Seed member, delegated character, room mapping, and authentication.
POST the production stream and feed accepted, draft, sentence, and output-ready frames fragmented
across byte boundaries. Assert raw response bytes, turn header, completed ledger state, one user
history row, ordered character rows, and final room pointer.

- [ ] **Step 3: Write an end-to-end disconnect and recovery test**

Disconnect after accepted, then have fake GET events return output-ready. Await retained recovery
completion and assert history is stored once. Repeat startup recovery for the same row and assert
no duplicate history rows are created.

- [ ] **Step 4: Write an end-to-end rollback compatibility test**

With `CHAT_STREAM_ENABLED=false`, assert new POST admission is hidden, reconnect for an existing
turn remains authenticated and functional, the dev route is hidden when `DEBUG=false`, and the
legacy conversation POST still returns its existing JSON contract.

- [ ] **Step 5: Write the 100-stream process-capacity test**

Use the real FastAPI application, dependency-overridden authentication, a fake shared upstream,
and an ASGI `receive`/`send` harness that does not buffer response bodies. Seed distinct members
and turns, start 100 POST or reconnect requests with `asyncio.create_task()`, and block each fake
upstream after `http.response.start`. Wait until all 100 report status 200 and assert:

```python
assert app.state.chat_stream_capacity.active == 100
assert fake_upstream.peak_active == 100
assert session_probe.open_sessions == 0
```

Issue a 101st authenticated request and assert status 503, error code
`CHAT_STREAM_CAPACITY_EXCEEDED`, `Retry-After: 1`, and no additional upstream call. Release one of
the 100 streams, wait for its task to finish, then assert a replacement request reaches status 200.
Finally release all streams and assert active capacity, active upstream responses, and open
database sessions all return to zero. Give each stream a different member and turn so this test
also proves there is no global member or generation lock.

- [ ] **Step 6: Run integration and concurrency tests and report cross-lane mismatches to the owning lane**

Run: `uv run pytest -q tests/test_conversation_stream_integration.py tests/test_conversation_stream_concurrency.py`

Expected: all integration scenarios pass. If an interface mismatch appears outside `app/main.py`,
stop this task and resume the worker that owns that file; do not broaden the integration lane.

- [ ] **Step 7: Run the complete backend test suite**

Run: `uv run pytest -q`

Expected: zero failures.

- [ ] **Step 8: Run static and migration checks**

Run:

```bash
uv run python -m compileall -q app
uv run alembic heads
git diff --check
```

Expected: compile succeeds, Alembic reports exactly `029_chat_stream_turn (head)`, and diff check
prints nothing.

- [ ] **Step 9: Review security-sensitive output**

Run:

```bash
rg -n "X-RQC-Internal-Token|tts_client_id|chat_svc_base_url|user_message" \
  app/services/chat_stream app/api/routes/conversation_stream.py
```

Inspect each match and confirm it appears only in request construction, field access, or explicit
redaction logic, never in log argument values or public response payload construction.

- [ ] **Step 10: Commit integration verification**

```bash
git add app/main.py tests/test_conversation_stream_integration.py \
  tests/test_conversation_stream_concurrency.py
git commit -m "test: verify production conversation SSE flow"
```

## Parallel Execution Handoff

Use the following execution order:

1. Execute Task 0 and merge it.
2. Dispatch Tasks 1 and 2 simultaneously in separate worktrees, review both, and merge Wave 1.
3. Dispatch Tasks 3 and 4 simultaneously in separate worktrees, review both, and merge Wave 2.
4. Dispatch Tasks 5 and 6 simultaneously in separate worktrees, review both, resolve only the
   documented `app/main.py` overlap, and merge Wave 3.
5. Execute Task 7 in the integration worktree and run the complete verification gate.

Every worker must return its commit hash, focused test output, changed-file list, and any interface
deviation. The integration owner rejects undocumented interface changes rather than adapting all
other lanes around them.
