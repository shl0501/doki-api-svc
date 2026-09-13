# Durable API Finalization Implementation Plan

> **For agentic workers:** Use `superpowers:subagent-driven-development` or `superpowers:executing-plans` to implement the checked steps below. This is the API-service task attached to the parent task's approved design. Do not reopen the service-ownership or public-response decisions.

**Goal:** Make accepted explicit call-end and automatic exhausted-run settlement work survive request cancellation, process restart, and transient downstream failures while preserving the existing iOS result flow and synchronous completed `/api/v1/calls/{call_id}/end` response.

**Architecture:** api-svc owns one durable finalization pipeline in its existing PostgreSQL database. The existing synchronous, idempotent chat-svc `/v1/runs/{run_id}/finalize` remains the remote operation. Two new tables separate a call's explicit end intent from a run's settlement work and cached result. Automatic settlement updates the relationship and run ledger but does not close the call until explicit end intent exists.

**Tech stack:** FastAPI, SQLAlchemy 2.x async, PostgreSQL/asyncpg, Alembic, uv/pytest, SQLite/aiosqlite tests. Follow the repository's direct service-to-SQLAlchemy pattern; do not add repository abstractions or a queue dependency.

**Workspace:** `/Users/johnhuh619/projects/api-svc/.worktrees/durable-finalization-20260907`.

**Spec:** ../specs/2026-09-07-durable-finalization-design.md. Repository decision sources are `AGENTS.md`, `llmwiki/index.md`, `llmwiki/decisions/ADR-0003-erd-v2-restructure.md`, `llmwiki/decisions/ADR-0006-pragmatic-layered.md`, and `llmwiki/decisions/ADR-0020-conversation-progression-ownership.md`.

## Global Constraints

- api-svc is the sole durable finalization orchestration owner. No chat-svc finalization queue, separate settlement push delivery path, or public `202` response.
- No iOS changes. Preserve `CallResponse`, `EndCallRequest`, result video selection, nullable `final_dialogue`, reason-code shape, and `mission_cleared` authority in chat-svc.
- Public calls remain non-resumable: no `resumed`, `session`, `active_call`, or public stream `call_id` field.
- Automatic settlement must not write `VideoChatting.status = 'ended'`, `ended_at`, or a `call_end` marker until `CallFinalizationIntent.end_requested_at` is non-null.
- Bind to the call captured when opening/message work was admitted. Never resolve a delayed end/settlement using `active_run`, `latest_run_id`, current stage, or current active call.
- Chapter identity comes from the actual run's top-level `chapterUid`, verified against the known character. It does not come from `chapter_for_stage(current_stage)` during settlement.
- No DB transaction, DB row lock, or leased connection spans a remote chat-svc request or a polling sleep.
- No schema writes in backoffice are needed: leave `CharacterChapter` unchanged. The new models are API-owned member/runtime data and must be excluded from content seeds.
- The migration parent is **`058_file_store_service_prefix`**, confirmed from its file. Add `059_durable_call_finalization.py` with `down_revision = '058_file_store_service_prefix'`; recheck the actual Alembic head immediately before implementation if the checkout changes.
- Do not deploy, run migrations against a shared database, or make external service calls for this task. Use stubs and disposable local test databases.

### Task 1: Persist and Execute Finalization Without Changing the Public Contract

## Why the current implementation loses or misattributes work

`app/api/routes/internal_chat_stream.py:apply_terminal` calls `persist_terminal_attempt`, which commits terminal state/history, then invokes in-memory `chat_svc.schedule_finalize` only for `NEW` message output. A process death between those actions loses the intent, and terminal replay does not schedule it again.

`app/services/conversation/service.py:end_call` finds the active run and then falls back to the most recent stream run for the member/character. Both it and `chat_svc._accumulate` infer the chapter from current relationship stage. A delayed end can therefore target a later run, and delayed settlement can be recorded under a later chapter.

`chat_svc._finalizes`, `_resets`, `_finalize_exhausted`, `_accumulate`, `_close_active_run`, and the exhausted branch of `_open_run` currently form multiple local orchestration paths. `MemberChapterSettlement.run_id` prevents duplicate ledger insertion, but it does not make intent durable, bind the call, preserve the result response, or protect a later run's shared `affinity_base`.

## File Map

Create:

- `app/models/chatting/call_finalization_intent.py`: call identity, explicit end timestamp, run association, call-completion bookkeeping.
- `app/models/chatting/chat_run_finalization.py`: immutable run context, durable retry state, and normalized result cache.
- `app/services/conversation/finalization_types.py`: the typed interfaces below, with no HTTP or DB side effects.
- `app/services/conversation/finalization.py`: admission binding, enqueue, claim, result ingestion, and explicit-end transaction helpers.
- `app/services/conversation/finalization_worker.py`: lifecycle runner, remote attempt execution, and bounded synchronous waiting.
- `alembic/versions/059_durable_call_finalization.py`.
- `tests/services/test_call_finalization.py`, `tests/test_call_finalization_worker.py`, `tests/migrations/test_call_finalization_migration.py`.
- `tests/integration/test_call_finalization_postgres.py`: opt-in disposable PostgreSQL concurrency tests; mark/skip when the dedicated test database URL is absent.

Modify:

- `app/models/chatting/chat_stream_turn.py`, `app/models/__init__.py`, and `app/models/chatting/__init__.py` if that package already uses exports.
- `app/services/conversation/service.py`, `app/api/routes/conversations.py`.
- `app/services/chat_stream/context.py`, `app/services/chat_stream/ledger.py`, `app/services/chat_stream/persistence.py`.
- `app/api/routes/conversation_stream.py`, `app/api/routes/internal_chat_stream.py`.
- `app/services/character/chat_svc.py`, `app/services/character/relationship.py`, and the delegated synchronous send call site in `app/services/character_chat/service.py`.
- `app/main.py`, `app/config.py`, `scripts/seed.py`.
- Existing call, stream, lifecycle, migration-chain, and non-resumable-contract tests listed in the validation section.
- `llmwiki/decisions/ADR-0020-conversation-progression-ownership.md`, relevant wiki index/log, and schema/API reference documents affected by the change. Read `llmwiki/policy.md` before writing wiki prose; its body prose must be Korean.

Do not create `app/services/conversation/call_runtime.py` or restore removed resume migrations/response snapshots on `VideoChatting`.

## Schema

Use SQLAlchemy `JSON().with_variant(JSONB, 'postgresql')` in both model and migration, `Uuid(as_uuid=True)`, timezone-aware timestamps, and the repository's BigInteger conventions. Do not use PostgreSQL-only JSON defaults in SQLite metadata tests.

### `call_finalization_intent`

| Column | Definition |
| --- | --- |
| `call_id` | BigInteger PK, FK `video_chatting.id ON DELETE CASCADE` |
| `run_id` | nullable String(128), UNIQUE, FK `chat_run_finalization.run_id`; once set, cannot change |
| `end_requested_at` | nullable timestamptz; first explicit `/end` timestamp, write once |
| `completed_at` | nullable timestamptz; call closure and response projection completed |
| `call_end_history_id` | nullable BigInteger FK `chatting_history.id ON DELETE SET NULL`; records the marker created during closure |
| `created_at` | non-null timestamptz |

Create this row with each newly created delegated `VideoChatting` in the same transaction. A duplicate call-start response returns the existing row. The unique run association enforces one call per bound run. A run may have no call, because ordinary text conversation also settles runs.

An old call can get an intent row lazily, but a missing legacy association must not be guessed from latest/current run. Only explicitly admitted work for that call can establish its binding. Do not mass-backfill speculative historical call/run associations.

### `chat_run_finalization`

| Column | Definition |
| --- | --- |
| `run_id` | String(128) PK |
| `member_id` | non-null BigInteger FK member CASCADE |
| `character_id` | non-null BigInteger FK character CASCADE |
| `chapter_uid` | non-null UUID; actual run identity, immutable |
| `affinity_base` | nullable JSON; the initial axes belonging to this run, immutable after first valid capture |
| `state` | String(16), non-null, CHECK in `idle,pending,running,succeeded` |
| `force_finalize` | non-null boolean, default false; sticky explicit-end/reset request |
| `request_version` | non-null integer default 0; increment on a newly persisted terminal check or promotion to forced finalization |
| `claimed_version` | nullable integer; request version captured by current lease |
| `requested_turn_no` | nullable integer; greatest positive message turn observed |
| `attempt_count` | non-null integer default 0; remote attempt count |
| `available_at` | non-null timestamptz; earliest retry/claim time |
| `lease_token` | nullable UUID; fresh value per successful claim |
| `lease_until` | nullable timestamptz |
| `last_error_code` | nullable String(64), bounded operational code, no transcript/token data |
| `settlement` | nullable JSON; validated `StoredSettlement` below |
| `created_at`, `updated_at` | non-null timestamptz |
| `completed_at` | nullable timestamptz; run settlement committed locally |

Indexes: `(state, available_at, run_id)`, `(state, lease_until)`, `(member_id, character_id, state)`. CHECK nonnegative counters and require a lease token/until/claimed_version for running state. Application mutations verify immutable identity on all idempotent inserts; a duplicate run with another owner/chapter is a conflict, not a silent replay.

### Existing turn change

Add nullable indexed `ChatStreamTurn.video_chatting_id` FK to `video_chatting.id ON DELETE SET NULL`. Capture it at initial admission and keep it unchanged on idempotent replay. This is internal finalization identity; it does not enable public call resume. Update the persistence-only assertion in `tests/test_non_resumable_call_contract.py` to permit and verify this internal association, while preserving every public no-resume assertion and absence of VideoChatting resume columns.

## Interfaces and Types

The following names are the handoff contract. Dataclasses can use frozen/slotted declarations. JSON encoding of `StoredSettlement` must use a UUID string and the exact listed keys.

```python
@dataclass(frozen=True, slots=True)
class RunIdentity:
    run_id: str
    member_id: int
    character_id: int
    chapter_uid: UUID
    affinity_base: dict[str, int] | None

@dataclass(frozen=True, slots=True)
class StoredSettlement:
    run_id: str
    chapter_uid: UUID
    passed: bool
    axes: dict[str, int] | None
    reason_codes: tuple[str, ...]
    final_dialogue: str | None
    applied_stage: int

@dataclass(frozen=True, slots=True)
class FinalizationClaim:
    identity: RunIdentity
    lease_token: UUID
    claimed_version: int
    force_finalize: bool
    requested_turn_no: int | None
    attempt_count: int

class AttemptOutcome(StrEnum):
    SUCCEEDED = 'succeeded'
    NOT_EXHAUSTED = 'not_exhausted'
    RETRY = 'retry'
    LEASE_LOST = 'lease_lost'

@dataclass(frozen=True, slots=True)
class CallEndState:
    call_id: int
    run_id: str | None
    completed: bool
    settlement: StoredSettlement | None
```

Transaction-scoped service functions do not commit and do not call HTTP:

```python
async def create_call_intent(db: AsyncSession, *, call_id: int) -> None: ...
async def capture_admitted_call(db: AsyncSession, *, member_id: int,
                               character_id: int) -> int | None: ...
async def register_run(db: AsyncSession, *, identity: RunIdentity) -> None: ...
async def bind_admitted_run(db: AsyncSession, *, turn_id: str,
                           identity: RunIdentity) -> ChatStreamTurn: ...
async def bind_call_run(db: AsyncSession, *, call_id: int,
                       identity: RunIdentity) -> None: ...
async def request_terminal_check(db: AsyncSession, *, turn: ChatStreamTurn,
                                 turn_no: int | None) -> None: ...
async def request_call_end(db: AsyncSession, *, member_id: int,
                           call_id: int, now: datetime) -> CallEndState: ...
async def claim_due(db: AsyncSession, *, now: datetime, lease_seconds: float,
                    run_id: str | None = None) -> FinalizationClaim | None: ...
async def ingest_settlement(db: AsyncSession, *, claim: FinalizationClaim,
                            remote: Settlement, now: datetime) -> AttemptOutcome: ...
async def finish_check(db: AsyncSession, *, claim: FinalizationClaim,
                       now: datetime) -> AttemptOutcome: ...
async def record_retry(db: AsyncSession, *, claim: FinalizationClaim,
                       error_code: str, now: datetime) -> AttemptOutcome: ...
async def complete_requested_call(db: AsyncSession, *, call_id: int,
                                  now: datetime) -> CallEndState: ...
```

Worker/facade functions own fresh short sessions and remote calls:

```python
async def process_claim(session_factory, claim: FinalizationClaim) -> AttemptOutcome: ...
async def run_one_due(session_factory, *, run_id: str | None = None) -> bool: ...
async def wait_for_call_end(session_factory, *, member_id: int, call_id: int,
                            timeout_seconds: float) -> CallEndState: ...

class FinalizationWorker:
    def __init__(self, session_factory, *, poll_seconds: float = 1.0): ...
    def start(self) -> None: ...
    def wake(self) -> None: ...
    async def stop(self) -> None: ...
```

Use the existing `chat_svc.Settlement` type for validated remote judgment, extended with actual `run_id` and `chapter_uid`. The normalizer must require PASS or FAIL, valid identity, dict axes or null, and a string-list reasonCodes. Existing nullable dialogue remains nullable. A malformed successful HTTP response is retryable unavailable data, not a FAIL judgment.

Add `chat_svc.resolve_run_identity(member_id: int, character_id: int, run_id: str) -> RunIdentity | None` as the read-only remote identity boundary. Reuse actual session/run responses in `_open_run` where possible. Do not infer identity from the local stage. Capture the initial baseline before first message generation, and never fill a missing baseline from a run already containing user turns; current axes at recovery time are not an initial baseline.

## Admission and Binding

1. In `ChatStreamLedger.admit`, capture the member/character's active call only when creating a new turn; retain the previously captured ID on replay. If more than one active call appears, raise an explicit conflict rather than selecting an arbitrary row.
2. The opening route currently resolves the run before `_admit_opening`. Capture its call in `StreamContext` before the remote await and pass that captured ID into opening admission. Never recapture after `ensure_run` returns.
3. Resolve/validate `RunIdentity` outside the DB transaction. `bind_admitted_run` then locks the admitted turn, registers or validates the run row, binds `turn.chat_svc_run_id`, and binds the intent for `turn.video_chatting_id`, all in one transaction before upstream generation starts.
4. Reject changing a turn's call/run identity or attaching a run already bound to a different call. Retries must observe the same identity. Never let a concurrent newer call steal old work.
5. A persisted `end_requested_at` found during binding sets `force_finalize`, increments request_version, and queues the run; if the run is already succeeded, call `complete_requested_call` in that transaction.
6. The synchronous delegated send path must register actual run context and use the call captured from its admission/request transaction before sending a user turn. It cannot remain a producer of unbound in-memory finalization work.

For absent run binding, reject explicit end with the existing503 without setting end_requested_at or blocking start/abandon. This applies to both new and legacy calls, including an in-flight opening that may be cancelled before binding. Accept durable end only after its run is provably bound. Do not invent a run, use latest-run fallback, or return a fabricated result.

## Explicit End and Automatic Settlement

### Explicit `/end`

Keep member authorization and 404 behavior before recording any intent. For delegated calls, `request_call_end` writes first end intent and queues the bound run. **The route commits this transaction before awaiting remote work.** The route then invokes `wait_for_call_end` using independent sessions. On completion, load the call/result from a fresh session so ORM objects from the pre-wait transaction cannot hide worker commits.

If a cached succeeded run already exists, `complete_requested_call` finishes the call immediately without another HTTP finalize. The normal successful response remains `200 CallResponse`: ended call fields, server verdict, current relationship stage as already used by the route, result video chosen from the pinned `mission_stage`, and cached reason codes/dialogue. Persisted `applied_stage` is audit/completion context; do not silently change the public stage semantics.

If no result arrives within `chat_svc_turn_timeout_seconds`, return existing `503 CHAT_SETTLEMENT_UNAVAILABLE`, `Retry-After: 1`. The durable intent/job remains. Client-supplied `mission_cleared` remains ignored. A request disconnect/cancellation must not delete or roll back a committed intent.

Non-delegated call behavior remains the existing local close without a server verdict. Already ended legacy calls retain their existing idempotent behavior; absence of a new result cache is not permission to attach a different run.

### Automatic message-terminal check

Inside `_persist_terminal_locked`, after validating a NEW message `output_ready` and before its transaction commits, call `request_terminal_check`. Do not enqueue for opening output, failed events, obsolete attempts, rejected payloads, or conflicting identities. Terminal history, completed status, and new intent commit or roll back together. Remove post-commit `schedule_finalize` from `internal_chat_stream.apply_terminal`; the only optional post-commit action is `worker.wake()`.

A replay needs no second enqueue because first acceptance and intent were atomic. Already succeeded runs remain succeeded. For an active run that is not exhausted, the worker records a checked generation and returns idle; a later terminal can queue it again. Never let this check clear a later force-finalize request.

### Ingestion and call closure

`ingest_settlement` verifies lease fencing and immutable run/chapter/member identity, then inserts the existing `MemberChapterSettlement` dedupe row and applies relationship changes. It caches the normalized result and marks the run succeeded in the **same transaction**. It closes an associated call only when that call's explicit `end_requested_at` is present.

`complete_requested_call` locks the call intent and VideoChatting row, verifies the bound succeeded run, and performs all of the following atomically: mission_cleared from the cached judgment; status ended; ended_at (first closure time); exactly one system/call_end marker with occurred_at equal to ended_at; call_end_history_id and completed_at on the intent. Repeated callers see completed_at and reuse the cached result. For legacy rows, reuse an existing marker for that call if one already exists; do not create a duplicate or remove historical duplicates in this migration.

Race prevention comes from locking and centralizing all closure writers, not checking `call.status` before a remote wait. All call-end mutations must occur behind this helper. Do not add a historical UNIQUE index that could make the migration fail on existing duplicate markers.

## Affinity and Relationship Correctness

Replace settlement's dependence on the mutable pair-wide `MemberCharacter.affinity_base` with the run's captured baseline. Extend `relationship.apply_settlement` with `affinity_base: dict[str, int] | None`; use `final_axes - that_run_base` once for a newly inserted run ledger entry. A late run A must neither read nor clear run B's baseline. A missing baseline means no affinity delta is fabricated; stage/outcome can still be applied and a bounded diagnostic code recorded.

Lock `MemberCharacter` while updating cumulative affinity and advancing stage, including across different run jobs for the same pair. Preserve stage's max semantics and existing chapter-UID lookup. The local chapter UID is pinned to the run; it must never be selected from current stage while ingesting. The new transaction remains atomic with the settlement ledger and job success. Only known duplicate-run constraint conflicts count as replay; unrelated integrity errors must roll back and be retried/logged rather than swallowed as successful duplicates.

## Claims, Retries, Fencing, and Shutdown

- Each poll claims at most one job per worker iteration. PostgreSQL selects pending due work or expired running work with `FOR UPDATE SKIP LOCKED`, changes it to running, increments attempt_count, creates a fresh UUID token, captures request_version, and commits. SQLite uses `BEGIN IMMEDIATE` before reading/mutating the claim.
- Lease duration defaults to `max(90.0, chat_svc_turn_timeout_seconds + 30.0)` seconds. Each remote call has the existing explicit finite timeout. If an exhaustion-check GET plus finalize can exceed that lease, renew the same token in a short transaction between those remote calls, or set the claim lease to at least the sum of their configured timeouts plus 30 seconds. Do not depend on a process-local lock for ownership.
- Retry delay after unsuccessful attempt n is `min(60.0, 2 ** min(max(n - 1, 0), 6))` seconds: 1, 2, 4, 8, 16, 32, then 60. This is bounded backoff, not a finite retry count. Pending accepted work is not discarded after N failures. Explicit repeated end may wake the worker but must not continuously reset retry timing or steal an active lease.
- At ingestion, retry release, or nonexhausted release, require matching run_id, running state, matching lease_token, and an unexpired lease. A stale response does not mutate settlement, relationship, or call state. Return LEASE_LOST; the next claimant can retrieve the idempotent remote result.
- A nonexhausted check with unchanged request_version and no force flag transitions to idle. If request_version increased or force_finalize became true while HTTP was in flight, transition to pending with immediate availability. Never overwrite the newer request_version or force flag with the claim snapshot.
- Any failed/uncertain remote attempt returns pending at the computed retry time, clears lease fields, and records a bounded code. On cancellation, either release using the matching token in a short protected cleanup or leave the lease to expire. Both preserve work.
- Use stable `clientActionId = uuid.uuid5(uuid.NAMESPACE_URL, 'api-svc:finalize:' + run_id).hex` for retries. Do not create a different logical action every attempt.
- Worker startup begins polling after REST transport is configured. Worker shutdown stops new claims and cancels/joins active work before REST clients or engine close; allow lease expiry to recover interrupted remote work. Keep shutdown cleanup in finally blocks so one client cleanup error cannot skip engine disposal.
- Catch and log iteration failures so a DB blip does not permanently kill the worker. Sleep/wake is process-local optimization; persisted due-work polling is the recovery mechanism. Expose bounded structured logs with run_id, call_id when known, attempt, delay, lease outcome, completion/retry code, and elapsed duration; never log full transcripts, tokens, or raw settlement payloads.

## Existing Entrypoints to Consolidate

Retire in-memory `_finalizes` as an owner and stop using `schedule_finalize` as a fire-and-forget durable promise. Adapt `send_turn` exhaustion detection to an awaited database enqueue before it returns. Adapt `_open_run` exhausted-run recovery and `_close_active_run` reset finalization to register/queue/wait through this same owner, never direct `_finalize_raw` plus `_accumulate`.

The prior-call reset flow must not look up a current run later in a background task and accidentally finalize the new call. Capture the old admitted/bound run before leaving its transaction. For an old call without explicit end intent, a forced reset may settle that pinned run but must not manufacture an explicit result-tap intent. Preserve existing abandon/free-chat complete semantics; do not turn `/abandon` into a judged `/end`.

### Start/reset/abandon serialization

Use the existing `_lock_call_pair` member/character serialization plus locked `VideoChatting` and `CallFinalizationIntent` reads for call lifecycle decisions; use the equivalent SQLite write-transaction protection in concurrency tests. Define a consistent lock order for these paths and ingestion, and keep all remote work outside this transaction. An API request that encounters unfinished accepted explicit end returns `409`, detail code `CALL_FINALIZATION_IN_PROGRESS`, and `Retry-After: 1`; it does not reset, abandon, supersede, or return the older call as a new start.

- `start_call`: under the pair/call/intent lock, check `end_requested_at != null && completed_at == null` before the empty-call duplicate shortcut or the current `existing.status = 'ended'` supersession branch. Return the retryable conflict in that case. Otherwise preserve ordinary non-resumable behavior: an empty duplicate returns the existing call, while a spoken prior call is superseded and a new call/intent is created. Capture the **old** call's bound run ID in this same transaction. If existing behavior requires that run to be settled before a new chapter is chosen, enqueue a forced reset of that old bound run in this same transaction; this does not set old `end_requested_at`. Remove late `active_run` discovery from `reset_for_new_call` and remove the process-local reset task as the owner. If no old binding exists, do not guess a target; no admitted bound run is available to reset.
- `abandon_call`: under the same locks, reject unfinished accepted explicit end with the same retryable conflict. Otherwise capture the call's bound run and mark this call locally ended in that reservation transaction, then commit **before** sending the existing run-kind-specific abandon/complete request. The existing abandon semantics tolerate a remote close failure; retain that behavior. The remote target is the captured bound run, never `active_run(member, character)` after the transaction. A later `/end` observes the already ended call and retains the existing ended-call behavior; it cannot create accepted settlement intent for a call already reserved as abandoned.
- `/end`: acquire the same lifecycle locks before deciding whether the call is active and accepting end intent. Therefore if end wins, later start/abandon conflict; if ordinary abandon/supersession wins, end sees the already ended call. There is no window where both judged end and unjudged abandonment are accepted for one call.
- Late reset execution only processes the old persisted run job. It cannot re-query the user's active journey and reset a newer run. Reset settlement without explicit end does not create a result-tap marker or run the explicit-call closure helper.
- Run-opening waits must read durable pending work for the member/character, not a local task dictionary, before choosing the next chapter. Keep waits bounded and return the existing unavailable error if required prior settlement is still unresolved. A retryable start conflict allows the ordinary fresh-call path to run after the earlier accepted end completes.

Test both transaction orderings of end-versus-start and end-versus-abandon, plus reset delayed until after another run has been opened. Assert that rejected conflicting requests do not mutate the pending call/intent or make any remote close request, and that any permitted reset/abandon targets the captured old run exactly.

## Implementation Steps and Required Tests

### Step 1 — Models and immutable admission binding

- [ ] Write failing model/migration tests for both tables, FK/unique/check constraints, revision parent 058, seed exclusions, and the deliberately narrowed internal non-resumable test.
- [ ] Add models and migration; create call intent with delegated call start and capture call ID on turn/opening admission.
- [ ] Test idempotent admission retains the original call after a newer call starts; run/chapter/owner rebinding conflicts roll back; no public resume field appears.
- [ ] Test registered baseline belongs to its run and recovery cannot replace it with current axes after turns were used.

### Step 2 — Atomic enqueue and worker state machine

- [ ] Write tests where an injected exception after intent insertion rolls back terminal history/status and intent together.
- [ ] Test terminal replay produces one logical request; opening/failed/rejected/obsolete events produce none.
- [ ] Implement claim, bounded backoff, exhaustion checks, process restart recovery, lease renewal/fencing, and shutdown.
- [ ] Test expired running lease is reclaimed; old token cannot retry-release or apply success; explicit end arriving during an active nonexhausted check stays queued.
- [ ] Test worker startup recovers rows created by a previous session without a wake call; an iteration exception is followed by a successful later iteration.

### Step 3 — Idempotent result ingestion and explicit facade

- [ ] Write the critical separation test: automatic settlement sets ledger/stage and caches reason codes but leaves call active, ended_at null, and call_end absent; later `/end` closes that exact call from cache with zero remote requests.
- [ ] Test explicit end before run binding returns503 without accepting a blocking intent; after binding, retry persists and completes the exact run. A cancelled unbound opening cannot permanently block the member/character pair.
- [ ] Test remote finalization success followed by injected local DB failure retries the same run/action and commits exactly one settlement, affinity delta, call closure, and marker.
- [ ] Test two simultaneous `/end` requests plus automatic terminal delivery converge on one marker/result and both successful callers receive the cached reason codes/dialogue.
- [ ] Test request cancellation after intent commit, cancellation while awaiting remote completion, and lease expiry all allow a new worker to complete the call without another client request.
- [ ] Test delayed run A after newer call/run B uses A's chapter and initial axes, advances stage with max semantics, and neither closes B nor clears B's baseline.
- [ ] Test a malformed 200 with no PASS/FAIL judgment remains pending; no FAIL verdict or call closure is fabricated.
- [ ] Test nondelegated calls and legacy ended calls retain current response behavior; unowned IDs remain 404 and do not create work.
- [ ] Route every existing finalization producer through the durable owner and remove competing direct apply paths.

### Step 4 — Lifecycle, PostgreSQL concurrency, and documentation

- [ ] Extend `tests/test_chat_stream_lifespan.py` to verify worker stop occurs before transport clear/client close/engine disposal, including construction and cleanup exceptions.
- [ ] Use a **file-backed** SQLite DB with separate sessions for concurrency tests. The existing in-memory fixture is sufficient for sequential state tests but cannot prove PostgreSQL claim semantics.
- [ ] Add opt-in PostgreSQL tests for two independent claimants, SKIP LOCKED behavior, lease expiry/reclaim fencing, concurrent ingestion of different runs sharing one MemberCharacter, and end-versus-terminal race. Use a dedicated disposable DB named by `FINALIZATION_TEST_DATABASE_URL`, never normal DATABASE_URL.
- [ ] Update ADR-0017: preserve API pull ownership, replace the stale Migration Order #4 outbox sentence, and explain durable background transaction ownership as the background equivalent of ADR-0006's request boundary. Keep public no-resume contract explicit.
- [ ] Update schema/reference docs and seed exclusions; no speculative historical run binding or shared-data cleanup.

The concurrency test oracle for every successfully ended call is:

```python
assert run.state == 'succeeded'
assert intent.completed_at is not None
assert call.status == 'ended'
assert call.mission_cleared is cached.passed
assert count_settlements(run.run_id) == 1
assert count_call_end_markers(call.id) == 1
assert marker.occurred_at == call.ended_at
```

Before explicit end, the automatic-settlement oracle is:

```python
assert run.state == 'succeeded'
assert intent.end_requested_at is None
assert intent.completed_at is None
assert call.status == 'active'
assert call.ended_at is None
assert count_call_end_markers(call.id) == 0
```

## Validation Commands

Run in the API worktree. Commands below do not authorize shared-database access.

```bash
uv run alembic heads
uv run pytest -q tests/migrations/test_call_finalization_migration.py tests/migrations/test_clean_rollout_chain.py tests/migrations/test_seed_roundtrip.py tests/test_non_resumable_call_contract.py
uv run pytest -q tests/services/test_call_finalization.py tests/test_call_finalization_worker.py tests/services/test_apply_settlement.py
uv run pytest -q tests/test_chat_stream_ledger.py tests/test_chat_stream_persistence.py tests/test_internal_chat_stream.py tests/test_conversation_stream_api.py tests/test_conversation_stream_concurrency.py tests/test_opening_stream.py
uv run pytest -q tests/routes/test_conversations_api.py tests/routes/test_conversations_send.py tests/test_chat_svc.py tests/test_chat_stream_lifespan.py tests/test_config.py
uv run pytest -q tests/integration/test_call_finalization_postgres.py
uv run pytest -q
python scripts/llmwiki validate
python scripts/sync-agent-skills --check
git diff --check
```

The PostgreSQL command should report a clear skip when its dedicated local test URL is absent; do not claim its concurrency coverage passed based on SQLite alone. If a disposable PostgreSQL instance is available, run the test with FINALIZATION_TEST_DATABASE_URL supplied securely by the environment and report actual results. Run Alembic upgrade/downgrade smoke tests only inside the disposable test harness. `alembic heads` is a local revision inspection and must show one head, 059 after this implementation.

## Completion Criteria and Non-Goals

Accepted explicit end and accepted message-terminal check intents survive process death after commit. Every applied run uses its pinned owner/chapter and per-run affinity baseline; one completed settlement can later close its bound call without another remote call. Automatic settlement alone leaves the call active. Every explicit successful `/end` preserves the current completed response and produces one call_end marker. All retry/cancellation/concurrency tests and required repo checks pass, with PostgreSQL execution or its explicit absence reported accurately.

This task does not implement call resume, client polling UX, result notifications, settlement push delivery, a chat-svc worker, a new public endpoint, historical reconciliation/backfill, content/catalog ownership changes, engine judgment changes, or deployment. The parent coordinates any narrow chat-svc admission/finalize safety changes separately.

## Preflight Clarifications

All transactions touching pair-owned runtime/call data and a run job acquire the existing member/character lifecycle serialization lock first, before any turn/job/call row lock. This includes terminal ingestion, binding, explicit end, start/reset/abandon and settlement ingestion. Job-only claim/renew/retry may remain independent but never acquire pair/call locks afterward. Use claim identity to take the pair lock before fenced ingestion. Add a real PostgreSQL end-versus-ingestion test.

Production PostgreSQL claim, due, expiry, renewal and fence comparisons use DB time after relevant waits, not caller-host wall clock. SQLite test clock injection must not alter the production authority.

### Additional Lifecycle Rulings

- Complete required prior settlement before pinning a new call mission_stage; use bounded waits outside transactions and recheck under the pair lock. Do not create a stage1 call whose run is chapter2 after old settlement advances progression.
- Reset/abandon of pinned FREE_CHAT uses existing chat /end and creates no PASS/FAIL job. Explicit public FREE_CHAT result behavior is unchanged; do not return a new null-verdict success to iOS.
- An automatic check of a remotely ABANDONED run with no settlement terminates without judgment and stops blocking new calls. Use an explicit terminal no-judgment disposition/state; no invented ledger, verdict, or call_end. A real completed settlement is still ingested.
- End requests without a provably bound run are rejected with existing503 before end_requested_at is set. This supersedes earlier unbound-intent handoff examples; call intent rows may still exist since start.

## Review Clarifications

All API-owned exit paths must use the same durable, exact-run cleanup operation: already-bound abandon, FREE_CHAT reset, and a late binding to a call that already ended. Persist the cleanup command with the local lifecycle change before remote I/O. `close_without_settlement` is an explicit sticky command field, not an error-code convention. Existing remote close endpoints remain in use; no new chat-svc queue or public iOS contract is introduced.

A validated remote ABANDONED run, or a FREE_CHAT run with status COMPLETED, can finish without judgment only when there is no accepted explicit judged end. A gated COMPLETED run with malformed or missing settlement remains retryable. Ordinary checks, forced resets and cleanup use this same distinction. New calls may supersede known unjudged retired runs, while explicit judged end must not accept a new intent that cannot complete.

PostgreSQL schema and seed gates include the complete migration test directory. Public schema equivalence and actual chat-svc finalized/replayed DTO parsing are checked independently of test doubles.
