# Bounded Chat Stream Relay

`CHAT_STREAM_BOUNDED_RELAY_ENABLED` defaults to `false`. Enable it only after
all serving Chat instances own accepted generation independently of their HTTP
observers, and mobile reconnect behavior has been verified. The legacy Chat
request-owned producer can be cancelled by upstream socket closure; deploying
this API code alone does not establish independent generation ownership.

## Limits

| Setting | Default | Scope |
| --- | ---: | --- |
| `CHAT_STREAM_RELAY_MAX_FRAMES` | 32 | Retained frames per observer, including the frame being sent |
| `CHAT_STREAM_RELAY_MAX_BYTES` | 65536 | Retained encoded bytes per observer, including the frame being sent |
| `CHAT_STREAM_RELAY_PROCESS_MAX_BYTES` | 8388608 | Shared retained encoded bytes across the process |
| `CHAT_STREAM_RELAY_MAX_AGE_SECONDS` | 10 | Frame enqueue to completion of send |
| `CHAT_STREAM_RELAY_SEND_TIMEOUT_SECONDS` | 5 | Each downstream send |

These limits do not enlarge the existing total request-owner cap (default 100)
or the binding/preparation waiter cap (default 32). Promotion still transfers an
existing request reservation. Each observer owns exactly one pump and one writer.

The queue budget is not a total RSS limit: the existing bounded SSE parser may
hold one transient input frame per active request (default maximum 262144 bytes),
plus parsed/normalized representations and HTTP/TCP buffers. Capacity planning
must include those allocations, the process request cap, worker count and replica
count; the 8 MiB queue budget must not be reported as total process stream memory.
Oversize encoded frames are rejected before enqueueing, never split or truncated.

## Behavior

The pump advances the existing normalized public-frame iterator independently
of downstream send. Count/byte overflow, excessive age or send timeout detaches
only that observer. EOF drains queued frames in order. Cancellation and source
or socket exceptions cancel and join both tasks, close the iterator and release
retained bytes. The response then closes the managed upstream and releases its
existing request lease. No generation cancellation API or failed-generation
ledger write is added.

Acceptance, immutable attempt-targeted retries, frame contents/order, audio
resolution and terminal reconciliation remain on the existing route path.
Terminal frames remain behind the existing reconciliation await. Reconciliation now requires a successful result and an exact committed local
member/character/run/job/attempt/terminal/status match. Lookup or apply failures
close the stream without a terminal, preserving recovery on the same turn.
An HTTP 200 stream start alone is not terminal success.

Disabling the flag affects newly constructed process capacity at restart. Drain
existing responses before removing the compatible Chat producer. This flag does
not change schemas or retry identities.

## Local Evidence Boundaries

`tests/test_relay_observer.py` exercises blocked sends, overflow, aggregate
in-flight accounting, source/socket exceptions, EOF, explicit close and both
asyncio and ASGI/AnyIO disconnect cleanup. The conversation route fixture runs
with both legacy and bounded capacity to preserve terminal and retry behavior.
`tests/integration/test_relay_backpressure.py` uses a real nonreading loopback TCP
socket and requires an observed filled send buffer and blocked drain.

The loopback test is not a multi-process API/Chat persistence test. Independent
Chat canonical commit, both TCP hops, retry to another replica, blocked API DB
apply, iOS and voice behavior, and offered-load qualification remain cross-service
release gates. No performance or release qualification follows from unit tests.
