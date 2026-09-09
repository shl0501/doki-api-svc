# Receipt progress diagnostics and controlled experiment

## Evidence and limits

The failed normal2 run reported 4984 READY SSE receipts with p95 local receipt latency 0.255 seconds, two FAILED independent-feed receipts around 29 seconds, over 3918 shared control queue-full events, and an end with API application about 60 seconds after Chat completion. These paths differ: READY SSE applies directly, while the fixed receipt consumer shares execution admission with lifecycle and recovery workers. These observations do not identify which stage caused the independent-feed lag.

## Diagnostics implemented

The protected capacity endpoint exposes `receipt_phases`. Each process retains at most 64 scalar recent records and 63 possible phase/outcome aggregates. No event/run/user IDs, payloads, error text, or dynamic labels are retained. Counts saturate at one million, per-record duration at one day, cumulative milliseconds at 1e12. Snapshots are copies and perform no database or network work.

Phases are loop, permit, ACK batch, individual ACK HTTP, enrollment lookup, claim HTTP, application transaction (including commit), manifest resolve HTTP, and remote release HTTP. Recovered application is also measured. `apply.completed` means the measured call/transaction returned normally, including DEFERRED, DUPLICATE, or QUARANTINED outcomes; it does not mean a product APPLIED effect. ACK batch items count successful durable ACK updates; individual ACK outcome event counters count finished HTTP attempts (including errors, cancellation, and timeout); ACK batch count is not an attempt count. Claim items count returned receipts. Permit requested/acquired/rejected records separate admission delay from ownership duration. Loop timeout/cancellation records include the innermost interrupted phase when known; an uninstrumented interruption is null. A temporary task-local exception reference distinguishes propagation from a previously handled error and is cleared at loop exit; only scalar labels are copied into metrics. The existing 60-second timeout, poll delay, transaction order, exception handling, batch size, and capacity remain unchanged. Duration measurement uses only monotonic clock reads.

## Proposed experiment, not implemented

First run unchanged scheduling with phase diagnostics and synthetic commit-to-claim-to-local-apply-to-ACK audit timing for FAILED and RUN_STATE separately from READY SSE. Inspect permit rejections versus ACK batch and application time before attributing the lag.

Only if receipt admission contention is demonstrated, compare a partition that reserves one of the existing four execution slots for the existing receipt consumer and permits three other control owners. Total control remains 4, finalization HTTP 4, database connections 6, total bounded execution waiters 4. No extra consumers or tasks. Avoid acquiring an outer permit before waiting for a narrower inner permit. Keep workload, deadlines, batch sizes, provider behavior, database schema, and source snapshots fixed. Report independent receipt lag and end latency together; a reserved idle slot can reduce lifecycle throughput.

ACK parallelism of two is a separate later experiment only if serial ACK work dominates; retain at most 20 references, await/cancel every child within the existing deadline, and obey HTTP4/DB6. A second fixed consumer can hold 40 claims and duplicate unleased ACK selection; it does not guarantee admission fairness and is not the first experiment.

For every alternative preserve durable apply before ACK, exact claim-token/digest/attempt/owner fencing, no ACK of deferred or quarantined facts, flag-off accepted-work drain, active lease ownership, accepted cutoff validation, and complete resource cleanup. No reservation, parallel ACK, or additional consumer is introduced by this diagnostic change.
