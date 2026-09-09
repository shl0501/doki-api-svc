# Receipt progress diagnostics and controlled experiment

## Evidence and limits

The failed normal2 run reported 4984 READY SSE receipts with p95 local receipt latency 0.255 seconds, two FAILED independent-feed receipts around 29 seconds, over 3918 shared control queue-full events, and an end with API application about 60 seconds after Chat completion. These paths differ: READY SSE applies directly, while the fixed receipt consumer shares execution admission with lifecycle and recovery workers. These observations do not identify which stage caused the independent-feed lag.

## Diagnostics implemented

The protected capacity endpoint exposes `receipt_phases`. Each process retains at most 64 scalar recent records and 63 possible phase/outcome aggregates. No event/run/user IDs, payloads, error text, or dynamic labels are retained. Counts saturate at one million, per-record duration at one day, cumulative milliseconds at 1e12. Snapshots are copies and perform no database or network work.

Phases are loop, permit, ACK batch, individual ACK HTTP, enrollment lookup, claim HTTP, application transaction (including commit), manifest resolve HTTP, and remote release HTTP. Recovered application is also measured. `apply.completed` means the measured call/transaction returned normally, including DEFERRED, DUPLICATE, or QUARANTINED outcomes; it does not mean a product APPLIED effect. ACK batch items count successful durable ACK updates; individual ACK outcome event counters count finished HTTP attempts (including errors, cancellation, and timeout); ACK batch count is not an attempt count. Claim items count returned receipts. Permit requested/acquired/rejected records separate admission delay from ownership duration. Loop timeout/cancellation records include the innermost interrupted phase when known; an uninstrumented interruption is null. A temporary task-local exception reference distinguishes propagation from a previously handled error and is cleared at loop exit; only scalar labels are copied into metrics. The existing 60-second timeout, poll delay, transaction order, exception handling, batch size, and capacity remain unchanged. Duration measurement uses only monotonic clock reads.

## Controlled experiment

First run unchanged scheduling with phase diagnostics and synthetic commit-to-claim-to-local-apply-to-ACK audit timing for FAILED and RUN_STATE separately from READY SSE. Inspect permit rejections versus ACK batch and application time before attributing the lag.

Only if receipt admission contention is demonstrated, compare a partition that reserves one of the existing four execution slots for the existing receipt consumer and permits three other control owners. Total control remains 4, finalization HTTP 4, database connections 6, total bounded execution waiters 4. No extra consumers or tasks. Avoid acquiring an outer permit before waiting for a narrower inner permit. Keep workload, deadlines, batch sizes, provider behavior, database schema, and source snapshots fixed. Report independent receipt lag and end latency together; a reserved idle slot can reduce lifecycle throughput.

ACK parallelism of two is a separate later experiment only if serial ACK work dominates; retain at most 20 references, await/cancel every child within the existing deadline, and obey HTTP4/DB6. A second fixed consumer can hold 40 claims and duplicate unleased ACK selection; it does not guarantee admission fairness and is not the first experiment.

For every alternative preserve durable apply before ACK, exact claim-token/digest/attempt/owner fencing, no ACK of deferred or quarantined facts, flag-off accepted-work drain, active lease ownership, accepted cutoff validation, and complete resource cleanup. The diagnostics alone do not change scheduling. The separate default-OFF reservation described below is the only scheduling experiment implemented; parallel ACK and additional consumers remain unimplemented.


## Default-OFF reserved execution slot

`CHAT_RECEIPT_RESERVED_SLOT_ENABLED=false` preserves the original single semaphore and existing behavior. When true, startup requires `CALL_FINALIZATION_CONCURRENCY >= 2`. The same budget uses two non-borrowable semaphore partitions: normal = total minus one, receipt = one. Only the existing run-event consumer (including its serial ACK pass) uses `receipt_permit`; all other callers use normal `permit`. No worker/task counts, HTTP lanes, database pool, deadlines, batch sizes, or poll delays change. The experiment is not enabled by this commit.

Both partitions share the existing aggregate active/waiting counters, global waiter maximum, rejection counters and 512-event ring. A free receipt slot may be acquired even when all waiter positions are occupied, because it does not join the queue. Aggregate limits remain four active/four waiting for the intended trial; no nested outer permit is held. Protected snapshots retain aggregate limit=4 and add only fixed `partitions.normal` and `partitions.receipt` limit/active/waiting values. An idle receipt slot cannot be borrowed, so three normal owners can saturate normal work while aggregate utilization is only three. This intentional lost utilization must be reported with end latency and independent receipt lag.

The motivation is 28 receipt admission rejections with an actual one-second retry delay (about 28 nominal seconds outside permit-acquisition wait totals). This supports testing actor admission progress; it does not establish that reservation will fix total receipt or end latency. The existing serial ACK batch remains unchanged. Compare one-factor runs using the same control4/HTTP4/DB6 totals and frozen workload, never combine with batch ACK in this trial.

The protected capacity response includes only the fixed `normal` and `receipt`
partition limit/active/waiting gauges when the reserved budget exists. Ordinary
OFF budgets omit `partitions`. This corrects the initial metrics adapter, which
filtered those gauges out, and permits observing the actual 3+1 split rather than
inferring activation from environment settings. Aggregate limits and execution
behavior are unchanged.
