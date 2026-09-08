# Durable call sessions and close

Migrations `063_finalization_retry_state` and `064_call_session_intent` extend the existing API lifecycle runner. The public POST/SSE and completed HTTP 200 end response remain unchanged.

## Admission and recovery

`CallFinalizationIntent.run_id` is the single call/run binding. Opening and messages reuse it. Before the first remote session POST, API stores a random per-call idempotency key and a versioned request containing the member/character IDs, character/stage UUIDs and permitted body fields. Voice, display name, carryover and background do not change on retry. Tokens, URLs and credentials are not persisted in that body.

The lifespan runner claims session intents and run finalizations with the same execution budget (default two slots). Its consumers alternate preferred work type. All session/end/pair observers share the existing limit of 128, and requests never create temporary workers. Claims commit before remote HTTP; bind/retry checks the DB clock, token, attempt and lease in a new short transaction. Session leases use the existing conservative finalization deadline and cleanup margin. A lease fences writes; it does not promise exactly-once external execution. Chat must atomically deduplicate the session key.

If the process exits after Chat creates a session but before API binds it, the expired intent repeats the fixed request. No client revisit is required. A call with ambiguous legacy dialogue and no binding/request remains `LEGACY_SESSION_RECOVERY_REQUIRED`; the API never guesses a latest run. Old nullable rows remain readable.

## Waiting and terminal races

A normal progress check for the current bound active call does not block its next message. The next message still validates the pinned remote run. Unknown contracts cannot authorize generation or early finalize. Explicit end, cleanup, exhausted runs and prior-run settlement remain barriers.

`attempt_count` counts all claims; `failure_count` counts consecutive dependency failures. `GENERATION_PENDING` is a normal one-second defer. A genuinely new terminal wakes normal deferral, including a terminal arriving during the old claim. Replay does not change request version or timing. Actual dependency backoff survives new terminals and force promotion. Successful checks reset failure state. Stale claims cannot release or complete replacement claims.

## Repeated-message work

For an already registered run with a known affinity baseline, stream binding reuses the durable member/character/stage identity instead of fetching the full run and history a second time. The single live usability GET still validates run, character, stage, any observable initial baseline, status and turn contract. Missing legacy baselines continue through remote identity resolution so they can be filled only from an untouched run. The lifecycle check and locked binding remain in place after that read.

Nested lifecycle helpers acquire the same PostgreSQL pair advisory lock once per outer transaction. The local proof is tied to that transaction object, never a process-wide or time-based cache. Commit and rollback require a new acquisition; acquisitions inside savepoints are not cached because rollback can release them. Independent PostgreSQL connections verify exclusion and reacquisition across these boundaries.

## End semantics

End intent is stored before waiting. If end wins before the first session claim, the empty call completes without creating a run. If creation may have started, the same request is recovered, bound and closed. New admission is rejected after end acceptance. An `ABANDONED_REENTRY` during an unbound session also blocks the next call until the fixed request is recovered and its exact run cleanup is confirmed; abandonment before the first claim prevents remote creation.

The worker reads the exact remote run and validates its character, stage and turn contract. FREE_CHAT closes through `/end`; it does not invoke `/finalize`, create a judgment or apply a stage settlement. It confirms `COMPLETED`, reconciles unfinished source references, then atomically stores the ended timestamp, one `call_end` marker and intent completion. The durable proof is a succeeded run with `close_without_settlement`, a completion timestamp and no settlement, plus explicit `USER_END`. A finite `ABANDONED` run does not satisfy that proof.

After confirmed close, a remote 404 may retire an API turn only when it has never recorded a generation job, attempt or event. It is marked `RUN_CLOSED_BEFORE_ACCEPTED`, with no invented Chat terminal/history. Admitted or committed generations are preserved and reconciled. Immutable completed stream replay remains available after closure.

## Rollout and verification

Apply 063 then 064 after 062. Old writers can insert nullable intents but do not understand fixed session keys or unjudged end completion; this is schema compatibility, not safe mixed-version traffic. Drain active calls and generation owners before switching API versions, and deploy Chat session atomicity with the new API. 064 refuses destructive downgrade; use a compatible reader and forward recovery while intents remain.

Regression coverage is in `tests/services/test_call_session.py`, `tests/test_call_finalization_worker.py`, `tests/test_chat_completion_recovery.py`, `tests/integration/test_call_session_postgres.py` and `tests/integration/test_call_finalization_postgres.py`. PostgreSQL tests require the dedicated `FINALIZATION_TEST_DATABASE_URL`; migrations require disposable database-creation privileges through `MIGRATION_TEST_DATABASE_URL`. The process-exit regression records a simulated remote session receipt and abruptly exits before local bind, then recovers the identical key/body using independent PostgreSQL connections.

Local synthetic capacity and real-provider capacity are separate validations. These regression tests do not claim a production 1,000-user capacity limit.
