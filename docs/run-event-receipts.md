# Canonical Generation Receipt Application

This is the supported generation slice of A2/A3, not completion of the entire
run-event projection plan. `CHAT_RUN_EVENTS_ENABLED` defaults to `false`.
Migration `069_run_control_projection` must precede this binary, including when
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
retry. Migration 068 must precede this code; downgrade refuses used markers.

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
axes, progression, or call-end effects. Normal check removal is a later step.

Legacy completed references without a trusted committed turn number must be
recovered before enabling receipt-driven completion. Migration 069 only adds schema. Completion recovery backfills at most 100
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
remain deferred and unacknowledged.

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
