# Canonical Generation Receipt Application

This is the supported generation slice of A2/A3, not completion of the entire
run-event projection plan. `CHAT_RUN_EVENTS_ENABLED` defaults to `false`.
Migration `074_generation_recovery_due` must precede this binary, including when
the flag is off: the fixed consumer keeps previously accepted ACK work alive.

## Applied Contracts

The parser validates the agreed Chat C6 `RunEventV1` envelope, 16 KiB item limit,
exact fields and SHA-256 digest over sorted compact UTF-8 JSON without `digest`.
Only authenticated internal transport supplies these events. The decimal string
terminal ID maps to the existing positive signed-64-bit SSE/ledger ID. Unknown
identities or unrepresentable references never create history.

READY and FAILED (including committed dialogue failures) are applied when the existing local
run, owner, character, stage, job and attempt binding matches. Acceptance lost
before local binding uses the bounded immutable manifest recovery described below. The API
does not infer an execution mode or manufacture another generation attempt.

The caller commits receipt identity, exact segment references, original terminal
timestamp, terminal state and ACK intent together. No HTTP occurs inside that
transaction. READY uses the receipt segment count; no dialogue text is stored or
fetched. The existing signed SMALLINT segment index permits at most 32768
segments; larger counts are quarantined rather than allocating an unbounded
list. Inserts flush in batches of 256. Existing opening-history suppression and
terminal-check scheduling remain in place.

A repeated identical receipt changes no history effect. A conflicting digest,
owner, terminal identity or already-persisted segment/timestamp manifest is
quarantined. ACK compacts metadata payload only; identity rows remain. Downgrade
is permitted only before the receipt table has been used.


Committed failures with an exact canonical reference and matching `committedTurnNo`
now write the same immutable history references as READY, preserving FAILED and
its original provider retryable hint. `chat_stream_turn.committed_turn_no` survives
receipt ACK compaction and forbids advancing the local attempt. Canonical point
and batch hydration accept only the exact FAILED terminal with this durable marker.
A finite dispatch refresh applies the signed failure receipt before evaluating a
retry. Migration 072 must precede this code; downgrade refuses used markers.

## SSE And Recovery

Private `terminal.data.runEvent` metadata is stripped from public bytes. When the
flag is enabled, the exact matching receipt is applied before terminal delivery;
its segment count and terminal identity must agree with the public frame. An old
terminal with no receipt uses canonical reconciliation.

All public terminal paths now require a successful local apply, regardless of
the receipt flag. A successful sweep boolean alone is insufficient: the exact
committed member/character/run/job/attempt/terminal/status must match. On apply
failure or pending recovery, the stream closes without a terminal. Its already
sent HTTP 200 only means the SSE connection started. Reconnect uses the same turn
and immutable attempt; existing durable reconciliation remains active.

One fixed receipt consumer shares the existing finalization execution budget and
HTTP pool. It handles at most 20 claimed events sequentially, without per-event
tasks. Ready work continues without the idle polling delay. ACKs use the exact
claim token/schema/digest; delayed ACK responses cannot clear a newer claim.
Local deferral commits before a five-second remote release. Turning the flag off
continues previously recorded deferred and ACK work.

## How A Receipt Ends

Chat keeps an event, and the delivery reservation it holds, until it is
acknowledged. Every claimed event therefore reaches an ACK:

- **Applied or duplicate** — acknowledged once the effect is committed.
- **Quarantined** — this service has decided it cannot use the event. The
  reason stays in `chat_run_event_receipt.error_code`; the receipt is
  acknowledged with the same exact claim token/schema/digest fencing.
- **Deferred** — released and retried (5 to 60 seconds, growing with age)
  until the event is `RECEIPT_GIVE_UP_SECONDS` (one hour) past its
  `committedAt`. Then the consumer moves it to quarantined, keeping the
  deferral reason as its `error_code`, and it is acknowledged.

One hour is twice the longest path on which a binding can still appear late
(the stale-call sweep, 30 minutes). A receipt whose age cannot be read keeps
waiting. Giving up happens only in the feed consumer; the SSE, recovery and
lifecycle callers of `apply_run_event` see the same outcomes as before.

Without an end, an event whose binding can never appear circulates forever.
Member withdrawal deletes `chat_run_finalization` and `chat_stream_turn`, so
every unacknowledged event of a withdrawn member's run is in that position. On
dev (2026-12-02) 316 deferred and 55 quarantined receipts, the newest a month
old, produced about five releases per second against Chat. Migration
`197_run_event_ack_ended` widens the `ack_pending` CHECK to quarantined rows
and must precede this binary.

## Remaining Enablement Gates

RUN_STATE uses Chat's dedicated monotonic control version, not its older run CAS
counter. Complete newer snapshots replace scalar state; lower versions cannot
regress it. Per-run/state-version identity is unique. The committed dialogue
cursor advances only through exact persisted committed turn numbers, in bounded
100-row reads. Failed attempts without committed dialogue do not advance it;
known pending opening work remains separately fenced.

Terminal RUN_STATE ACK waits for the contiguous cursor through usedTurns/cutoff
and all known pending local requests. Existing lifecycle/settlement application
also requires this fence when receipt mode is enabled or a projection exists;
it checks the lifecycle result's cutoff as well. FREE close may have null cutoff
and unlimited turnLimit; usedTurns remains its committed dialogue boundary.
State events only wake existing completion work. They do not fabricate settlement,
axes, progression, or call-end effects. The separate event-driven recovery flag removes normal checks as described below.

A projection can stop advancing when its RUN_STATE successor never arrives (the run
closed while Chat's producer was off, or after its state channel was cleaned up). The
settlement paths therefore copy closure they have already confirmed into the projection
before the fence: a validated settlement is COMPLETED closure, and an unjudged retire
passes the REST snapshot's terminal status and used turns (`confirm_closure`). This only
moves status/admission forward and never regresses a terminal projection; the committed
dialogue cursor still gates completion. Without it, a stale ACTIVE projection kept
`GENERATION_PENDING` forever and new calls on the pair waited 60 s for a 503 (dev 2026-10-26).
With confirmed closure, a run that has no projection at all (created while receipts were off,
or before them) settles on the legacy path — the worker has already reconciled its turns over
REST — so enabling `CHAT_RUN_EVENTS_ENABLED` does not strand those runs at `control_missing`.
Paths without confirmed closure (for example readiness wake-ups) still require the projection.

Legacy completed references without a trusted committed turn number must be
recovered before enabling receipt-driven completion. Migration 073 only adds schema. Completion recovery backfills at most 100
exact prior applied READY receipt references per invocation; it is restartable and never infers turn order from
history timestamps. Canonical READY reconciliation records the source turn number
when available. Unknown old references remain a rollout gate.

The flag is off; no remote changes or product-scale qualification are included.
Actual iOS/voice and multi-service crash/reconnect tests remain release gates.

## Lost Acceptance Recovery

A deferred `TURN_NOT_BOUND` or `ATTEMPT_NOT_BOUND` receipt triggers one bounded
`POST /internal/run-events:resolve` lookup outside database transactions. The
request sends only the exact owner/run/job/attempt/terminal tuple; a response must
match every reference and supply the immutable client message ID, turn number,
operation kind, and original attempt execution mode. Limits are 20 references,
16 KiB request and 64 KiB response.

Recovery only binds an existing same-owner/client/run/operation turn. Initial
binding requires pending attempt zero and source attempt one. A newer retry
requires the already-submitted pending retry and the same job. A savepoint rolls
back binding changes unless receipt application succeeds, so validation errors
or history write failures cannot leave a partial binding. No new request, turn,
or generation attempt is manufactured. Unknown runs and missing local requests
remain deferred until the give-up age above.

Pinned opening streams contain a first `output_ready` without an `accepted`
frame. Its validated execution mode and the existing opening request identity
bind that first terminal in the same transaction as receipt/history application.
A failed application rolls the binding back; no canonical GET or new generation
is needed before successful public delivery.

## Local Bound Admission

`CHAT_BOUND_RUN_ADMISSION_ENABLED=false` separately gates the A1 admission path.
With the flag enabled, a complete fixed call-session request is checked against
its local member, character and run stage, idempotency key and dispatch timestamp.
A matching pin admits the next POST without any remote status GET. Local call-end,
completion and run-finalization fences still apply; Chat's acceptance transaction
remains authoritative for mutable run admission. Pin mismatches fail closed.

Legacy calls without a fixed request use the authenticated scalar
`GET /internal/v2/runs/{run_id}/control`, limited to 16 KiB with the shared finite
transport deadline and reserved control capacity. Owner/run/character/stage and
counter consistency are validated. This read never supplies dialogue or settlement
axes. Unlimited FREE_CHAT remains admissible regardless of usedTurns. The default
flag-off path preserves its existing full-run compatibility read.

An authoritative RUN_NOT_FOUND or CHAPTER_NOT_ACTIVE POST rejection schedules one
existing durable run recovery job, after releasing the stream lease. Other transient
capacity or generation errors do not invalidate the immutable pin or create a
replacement generation. No successful admission is inferred from the local pin.


## Event-Driven Recovery

`CHAT_EVENT_DRIVEN_RECOVERY_ENABLED=false` gates A4. Enabling requires run events,
lifecycle commands and batch history. Normal READY/FAILED receipt application no
longer schedules a full-run check. New RUN_STATE exhaustion or closure wakes the
existing canonical lifecycle flow; its final effects and ACK still wait for the
contiguous generation boundary and local pending requests. A live scalar projection
finishes old normal checks without HTTP. A missing projection or lifecycle boundary
uses the 16 KiB control read; this never supplies judgment axes.

History pages and conversation previews skip pre-read reconciliation under this
flag and hydrate persisted exact references with bounded canonical batches. Missing
history cannot be manufactured by a GET. One control consumer owns due recovery,
using at most 20 leased turns and a 60-second operation deadline per batch. Initial
admission and accepted attempts schedule a due intent after 30 seconds. Retries use
five-second exponential backoff capped at 60 seconds. Invalid canonical identities
are quarantined with a reason; cancellation and application failure retain a finite
lease. Database clocks determine claims and expiry. Recovery shares the existing
control execution budget, releasing it between accepted and legacy batches.

`POST /internal/generations:recover` retrieves metadata receipts for exact accepted
owner/run/job/attempt/client/mode references without needing the unknown terminal
cursor. A known active attempt returns null; per-item identity errors are isolated.
A legacy terminal without a receipt or an unbound submitted attempt uses one bounded
compatibility point lookup capped at 1 MiB, never a new generation POST. Canonical closure plus a
fresh missing response may retire an unaccepted local request. Completed pre-receipt
rows recover their turn markers using exact canonical batches and existing source
timestamp/history-count checks, preserving original history IDs and immutable keys.

Migration 074 is additive and performs no backfill DML. Partial indexes bound due
queries independently of completed history. `recovery_owner_version=1` keeps already
owned work draining if the flag is turned off; the rollback query has its own partial
index. Downgrade refuses unfinished owned recovery, marker-pending work or quarantine metadata; drained historical ownership does not block it. PostgreSQL DDL uses a 500 ms lock timeout and 10-second statement timeout. The flag
remains off pending paired-service fault and capacity qualification.
