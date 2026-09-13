"""Own a database session's cleanup until it has actually finished.

Cancelling a task that is closing a session must not let that task return
before the close, or the invalidate that replaces a failed close, is done. A
single `asyncio.shield` is not enough for this: it keeps the inner close from
being cancelled, but the outer task still leaves at the shield's await point,
and everything that task was holding - a work permit, a lease, a slot - is
handed back while the driver still owns the connection.

The drain below owns the cleanup as its own task, absorbs every cancellation
delivered while that task is still running, and re-raises `CancelledError`
afterwards so a cancelled caller stays cancelled. A cleanup that fails keeps
its own exception and is never reported as a successful close.
"""
from __future__ import annotations

import asyncio


async def drain(cleanup, *, cancelled: bool = False, on_error=None) -> None:
    """Run `cleanup` to completion, however often the caller is cancelled.

    `cancelled` starts True when the caller was already cancelled before the
    cleanup began, so the caller stays cancelled even if no further cancellation
    arrives. `on_error` observes a cleanup failure that a cancellation is about
    to overtake; it does not decide whether the failure propagates.
    """
    closing = asyncio.create_task(cleanup)
    while not closing.done():
        try:
            await asyncio.shield(closing)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break  # Retrieve the real result below, preserving cancellation.
    try:
        closing.result()
    except Exception as exc:
        if cancelled and on_error is not None:
            on_error(exc)
        raise
    finally:
        # A cancelled caller stays cancelled. The cleanup failure above is kept
        # as this error's context rather than being dropped.
        if cancelled:
            raise asyncio.CancelledError


async def close_session(session, *, interrupted: bool, timeout: float,
                        propagate_failure: bool):
    """Give this session's connection back, one bounded leg at a time.

    `interrupted` marks a body that was cancelled or timed out. Its driver may
    still own a live cursor, and closing in that state is the leg most likely to
    hang, so the connection is discarded directly instead.

    `propagate_failure` is the policy the caller chose for a close that failed
    and was recovered by an invalidate. A runner propagates it, because a broken
    cleanup must not reach a polling loop looking like an ordinary retryable
    error. A request path does not, because a request that already committed
    should not turn into a 500 over its own cleanup; it gets the exception
    returned so it can report and count it.

    Either way the connection is discarded rather than handed back to the pool,
    and an invalidate that also fails always propagates: an uncertain connection
    is never reported as closed.

    `timeout` bounds each leg separately. An interrupted body spends one leg, so
    it finishes within `timeout`. A close that fails and then invalidates spends
    two, so it can take up to twice that.
    """
    if interrupted:
        async with asyncio.timeout(timeout):
            await session.invalidate()
        return None
    try:
        async with asyncio.timeout(timeout):
            await session.close()
    except Exception as failure:
        async with asyncio.timeout(timeout):
            await session.invalidate()
        if propagate_failure:
            raise
        return failure
    return None
