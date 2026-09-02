# Production Conversation SSE Backend Design

## Objective

Promote the existing development-only chat-svc SSE relay into an authenticated,
production-grade conversation API while preserving the current platform-owned
conversation history. This work covers api-server, its database, chat-svc integration,
terminal delivery, operational configuration, and backend tests. It does not include iOS or other
client implementation.

> **Revision (2026-09-02).** The in-process recovery registry described in the original
> design has been removed. api-server no longer persists anything from the relayed stream; the
> relay is a pure pass-through. chat-svc now owns terminal delivery through a lease-backed
> outbox worker that calls api-server's internal endpoint
> `POST /internal/chat-stream/turns/terminal`. Sections below reflect the current design.

## Decisions

- The public API is character-oriented. Clients never receive or choose a chat-svc `runId`.
- The existing `POST /api/v1/conversations/{characterRef}/messages` 201 JSON endpoint remains
  unchanged for compatibility.
- The new endpoint is `POST /api/v1/conversations/{characterRef}/messages:stream`.
- Reconnection uses `GET /api/v1/conversations/{characterRef}/turns/{turnId}/events` with an
  optional numeric `Last-Event-ID` header.
- api-server owns authentication, character-to-chat-svc mapping, run creation, platform turn
  identity, and conversation persistence.
- chat-svc remains the source of truth for generation events and relationship progression.
- api-server uses direct request-bound relay and a durable database ledger. Terminal
  persistence is driven by chat-svc's outbox worker, so api-server keeps no process-local
  state that is not reconstructable from the database. Redis is intentionally out of scope.
- A downstream disconnect does not cancel chat-svc generation or terminal delivery.
- One api-server process must support 100 simultaneous downstream SSE streams. This is a
  functional capacity target, not a horizontal-scaling requirement.

## Non-goals

- No client-side SSE parser or UI changes are included.
- No change is made to chat-svc event names or payload semantics.
- Draft events are not persisted or replayed by api-server.
- Existing synchronous local-LLM fallback behavior is not converted to token streaming.
- Photos, playback selection, and local TTS response assembly are not added to the new SSE
  contract. The stream endpoint is available only for characters delegated to chat-svc.
- No new Redis, Kafka, Celery, or separately deployed worker is introduced.

## Public API Contract

### Submit and stream

```http
POST /api/v1/conversations/{characterRef}/messages:stream
Authorization: Bearer <platform-token>
Accept: text/event-stream
Content-Type: application/json

{
  "message": "안녕하세요.",
  "client_message_id": "01J...",
  "stage": 1,
  "tts_client_id": "optional-capability"
}
```

`client_message_id` is required, contains 1 to 128 characters, and is stable across retries.
Whitespace-only values are invalid. `tts_client_id` keeps the existing validation and secrecy
rules and is forwarded to chat-svc without being logged or stored.

The successful response is `200 text/event-stream` with
`X-Chat-Turn-Id: <opaque-uuid>`. The header lets a caller recover even if the connection closes
before the first body frame. api-server relays chat-svc frames from the first upstream frame
without changing their `id`, `event`, or `data` fields. Supported upstream events are
`accepted`, `draft_delta`, `draft_reset`,
`sentence`, `audio`, `video`, `output_ready`, and `failed`. Comments and keepalives are relayed.

Retries with the same member and `client_message_id` return the same platform `turnId`. A retry
whose character or normalized message differs returns `409 CLIENT_MESSAGE_ID_REUSED` before
streaming begins.

Characters without `character.chat_character_id` return `409 CHAT_STREAM_NOT_AVAILABLE`. The
existing synchronous endpoint remains their supported path.

### Reconnect

```http
GET /api/v1/conversations/{characterRef}/turns/{turnId}/events
Authorization: Bearer <platform-token>
Accept: text/event-stream
Last-Event-ID: 17
```

api-server verifies that the turn belongs to the authenticated member and character, resolves
the internal run, and requests chat-svc `GET /v1/runs/{runId}/events`. Only durable chat-svc
events are returned. Draft events are never reconstructed. A missing `Last-Event-ID` is treated
as zero. Invalid or negative cursors return 400 before the stream starts.

When chat-svc is temporarily unavailable, api-server returns `502 CHAT_STREAM_UNAVAILABLE`.
api-server does not duplicate chat-svc's durable event payloads in the platform database.

### Pre-stream errors

Authentication and validation errors retain platform status codes. chat-svc error status,
public body, `Content-Type`, `Content-Encoding`, and `X-Request-Id` are preserved. Internal
tokens and private URLs are never forwarded. After a 200 response begins, transport failure is
represented by stream termination; the client recovers through the reconnect endpoint.

## Durable Turn Ledger

Add a `chat_stream_turn` table and SQLAlchemy model with these fields:

| Field | Type | Purpose |
| --- | --- | --- |
| `id` | string UUID, primary key | Public opaque `turnId`. |
| `member_id` | bigint FK | Authenticated owner. |
| `character_id` | bigint FK | Public conversation character. |
| `chatting_room_id` | bigint FK | Target platform history room. |
| `client_message_id` | varchar(128) | Retry identity. |
| `user_message` | text | Normalized message committed at terminal success. |
| `chat_svc_run_id` | varchar(128), nullable | Internal run selected by api-server. |
| `generation_job_id` | varchar(128), nullable | Job learned from `accepted`. |
| `status` | varchar(24) | `pending`, `streaming`, `completed`, or `failed`. |
| `last_event_id` | bigint | Highest durable upstream event processed. |
| `terminal_event_id` | bigint, nullable | Durable terminal cursor. |
| `created_at` | timestamptz | Admission time. |
| `updated_at` | timestamptz | Last state transition. |

The table has a unique constraint on `(member_id, client_message_id)` and indexes on
`status` and `(member_id, character_id, created_at)`.

Status transitions are monotonic:

```text
pending -> streaming -> completed
                    \-> failed
pending ----------------> failed
```

Terminal persistence uses a transaction that locks the turn row. Reprocessing a terminal event
is a no-op after the same terminal event ID has been committed.

## Components and File Boundaries

### Ledger

`app/models/chatting/chat_stream_turn.py` owns the ORM model. A focused
`app/services/chat_stream/ledger.py` owns admission, cursor advancement, unfinished-turn scans,
and terminal state transitions. Routes and transport code do not issue direct ledger SQL.

### Upstream transport

`app/services/chat_stream/upstream.py` owns chat-svc URLs, trusted headers, long-lived HTTPX
requests, safe response headers, and resource cleanup. One lifespan-owned `httpx.AsyncClient` is
shared by all request streams so connection pooling is bounded per process. Closing
one upstream response never closes the shared client. The client uses a dedicated streaming
timeout with unlimited read duration and environment-backed HTTPX connection limits.

`app/services/chat_stream/sse.py` incrementally parses arbitrary byte chunks into complete SSE
frames without decoding partial UTF-8 code points. It exposes each frame's raw bytes, event
name, optional numeric ID, and parsed JSON data while preserving raw bytes for relay.

### Terminal persistence

`app/services/chat_stream/persistence.py` converts `output_ready.segments` into the existing
`chatting_history` user and character rows. It updates `chatting_room.last_chatting_id` in the
same transaction. It does not run photo, playback, local LLM, or local TTS flows. It is invoked
only by the internal terminal endpoint, never by the relay.

### Relay and terminal delivery

The request coroutine directly relays the chat-svc POST or GET stream byte-for-byte. It does not
advance the durable cursor, persist frames, or schedule finalize. When the downstream
disconnects, the route simply closes the upstream response; nothing is retained in the process.

Terminal persistence is owned by chat-svc. When a generation attempt reaches `output_ready` or
`failed`, chat-svc writes a row to its `terminal_delivery_jobs` outbox in the same
transaction, and its `chat-terminal-delivery-worker` (lease-backed, safe to run with multiple
replicas) delivers it to
`POST /internal/chat-stream/turns/terminal` on api-server, authenticated with
`X-RQC-Internal-Token`. The worker retries on 429, 5xx, and transport errors, and marks the
job permanently failed on 409 or any other 4xx.

`app/api/routes/internal_chat_stream.py` resolves the turn by `(member_id, client_message_id)`,
binds the accepted attempt if the relay never observed one, and calls `persist_terminal`. The
endpoint is idempotent: a repeated delivery returns `{"outcome": "replay"}` without writing
history twice, and a stale or mismatched attempt returns 409 so the worker stops retrying. On a
new `output_ready` for a MESSAGE turn the endpoint schedules the chat-svc finalize call.

Because delivery is driven from chat-svc's durable outbox, an api-server restart, a downstream
disconnect, or a horizontally scaled api-server deployment all leave persistence unaffected.

### Routes

`app/api/routes/conversation_stream.py` owns both production endpoints and requires
`get_required_member_id`. It resolves the character and room, rejects non-delegated characters,
uses the ledger for admission, and directly relays the parsed upstream stream. The existing
`dev_chat.py` remains a debug diagnostic route but delegates low-level transport behavior to the
new upstream module to avoid divergent header and cleanup rules.

Routes use `AsyncSessionLocal` only inside short admission and ownership transactions. No
`AsyncSession`, ORM entity, or checked-out database connection is captured by a
`StreamingResponse` generator. Immutable IDs and scalar values are copied out before the response
starts. Authentication remains dependency-driven because it does not hold a database session.

### Lifespan

`app/main.py` constructs the shared HTTPX client, upstream adapter, and capacity guard, and
closes the client on shutdown before the database engine is disposed. There is no startup scan
and no background task to drain.

## Backpressure and Limits

- Each parsed SSE frame is limited by `CHAT_STREAM_MAX_FRAME_BYTES` before JSON parsing.
- Direct relay relies on HTTP backpressure. chat-svc remains responsible for draft gap detection
  and emits `draft_reset` when its ephemeral draft transport loses continuity.
- `message` is limited to 4,000 characters and normalized by trimming outer whitespace.
- api-server does not duplicate chat-svc's run-level generation lock. It preserves upstream
  `409 GENERATION_IN_PROGRESS` responses.
- Keepalives from chat-svc are passed through. api-server does not generate an additional
  keepalive while upstream traffic is active.
- A process-wide capacity guard permits at most 100 active downstream POST and reconnect streams
  by default. Capacity is acquired before opening chat-svc and released in every completion,
  disconnect, and error path. When no slot is immediately available, api-server returns
  `503 CHAT_STREAM_CAPACITY_EXCEEDED` with `Retry-After: 1` before streaming begins.
- The shared HTTP connection pool defaults to 120 connections, which must be at least the
  downstream stream limit. This is a resource bound, not a queue for unlimited work.

## Security

- Production endpoints require a valid platform member and never use debug-member fallback.
- api-server constructs `X-User-Id` and `X-RQC-Internal-Token`; caller-provided versions are
  ignored.
- A member cannot access another member's turn, even with a valid `turnId`.
- `tts_client_id`, internal tokens, private URLs, and upstream response bodies beyond configured
  limits are not logged.
- Only `Content-Type`, `Content-Encoding`, `Cache-Control`, `X-Accel-Buffering`, and
  `X-Request-Id` may be copied from upstream. `X-Chat-Turn-Id` is generated by api-server and is
  included in CORS exposed headers together with `X-Request-Id`.

## Configuration and Infrastructure

All operationally adjustable values are environment-backed settings:

- `CHAT_STREAM_ENABLED=false` controls new production admission.
- `CHAT_STREAM_MAX_FRAME_BYTES=262144` limits one buffered SSE frame.
- `CHAT_STREAM_SHUTDOWN_GRACE_SECONDS=5` bounds graceful shutdown of in-flight relays.
- `CHAT_STREAM_MAX_CONCURRENT_STREAMS=100` limits active downstream POST and reconnect streams per
  api-server process.
- `CHAT_STREAM_HTTP_MAX_CONNECTIONS=120` bounds the shared chat-svc HTTP connection pool.
- `CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS=20` bounds idle reusable chat-svc connections.
- `CHAT_SVC_INTERNAL_TOKEN` authenticates both outbound chat-svc calls and inbound
  `POST /internal/chat-stream/turns/terminal` deliveries. chat-svc must be configured with the
  same value as `RQC_API_SVC_INTERNAL_TOKEN`, plus `RQC_API_SVC_BASE_URL` pointing at api-server.

Settings validation requires all limits to be positive, keepalive connections not to exceed total
connections, and total HTTP connections to be at least the downstream stream limit.

Existing `CHAT_SVC_TURN_TIMEOUT_SECONDS` controls connection and admission work; active stream
reads remain unbounded.

Responses set `Cache-Control: no-cache, no-transform` and `X-Accel-Buffering: no`, omit
`Content-Length`, and preserve upstream `Content-Encoding`. Deployment documentation requires
proxy buffering and transformation to be disabled and the platform idle timeout to exceed the
chat-svc keepalive interval.

## Observability

Structured logs cover admission, downstream disconnect, and terminal persistence through the
internal endpoint. Fields include platform `turnId`, character ID,
generation job ID when known, event ID, and latency. User message text, `tts_client_id`, tokens,
and raw terminal payloads are excluded. The existing health endpoint is unchanged.

## Testing

Tests use TDD and include:

- migration and model constraints;
- admission retry and conflicting payload behavior;
- SSE parsing across arbitrary byte and UTF-8 boundaries;
- raw frame, keepalive, status, and allowlisted-header relay;
- gzip error response preservation;
- trusted identity headers and internal-token non-disclosure;
- downstream disconnect closing the upstream response without any database write;
- internal terminal endpoint authentication, idempotent replay, and 409/422 rejection;
- atomic `chatting_history` and `last_chatting_id` persistence;
- owner and character isolation on reconnect;
- production route availability when `DEBUG=false`;
- backward compatibility of the existing 201 JSON endpoint;
- an end-to-end fake chat-svc stream proving the relay is byte-for-byte and leaves the ledger
  and history untouched;
- a deterministic concurrency test that holds 100 downstream streams open simultaneously,
  rejects the 101st with the documented 503 response, then proves that a released slot is reused;
- database-session instrumentation proving that no checked-out session remains attached to an
  open SSE response;
- concurrent streams for different members proving there is no global user or generation lock.

## Parallel Implementation Strategy

The work is split into file-exclusive lanes to reduce merge conflicts.

1. **Ledger lane:** migration, ORM model, and ledger repository.
2. **Transport lane:** environment-backed settings, SSE parser, upstream HTTPX client, and
   transport tests.
3. **Persistence and recovery lane:** platform history transaction, retained background tasks,
   and startup recovery. This lane begins after ledger and transport interfaces are fixed.
4. **API lane:** schemas and production routes. This lane begins after ledger and transport
   interfaces are fixed and integrates with persistence and recovery before completion.
5. **Integration lane:** lifespan, deployment documentation, end-to-end tests, and full
   regression verification. This lane runs after component lanes merge.

Agents work in isolated worktrees and do not edit another lane's files. Each lane ends with its
focused tests and a commit. Integration is performed in dependency order, followed by the full
backend2 test suite.

## Rollout

1. Apply the migration and deploy api-server with the production route behind
   `CHAT_STREAM_ENABLED=false`.
2. Run internal canaries against the production route and verify terminal persistence and
   recovery logs.
3. Run the 100-stream concurrency gate against one production-equivalent api-server process and
   confirm connection counts, terminal persistence, and slot release.
4. Enable the route for authenticated test members, then expand by configuration.
5. Keep the existing synchronous endpoint throughout rollout and rollback.
6. Rollback disables new admission while allowing existing terminal recovery to continue.

## Acceptance Criteria

- An authenticated delegated character turn streams chat-svc bytes through the production API.
- The platform stores the user message and final character segments exactly once.
- Client disconnect does not cancel generation or persistence.
- api-server restart recovers accepted unfinished turns through durable events.
- Reconnect honors numeric `Last-Event-ID` and enforces ownership.
- Production mode exposes the new route while the debug route remains hidden.
- The existing synchronous conversation API and its tests remain unchanged.
- All focused and full backend2 tests pass, including compressed error relay.
