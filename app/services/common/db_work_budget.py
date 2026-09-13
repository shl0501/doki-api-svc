"""Cap concurrent background database work inside one shared connection pool.

The pool is a single physical budget. Fixed background loops and request work
both draw from it, and a saturated set of loops used to leave a request waiting
for a connection that only a worker could release. What prevents that is a
ceiling on how many background database operations may hold a connection at
once, not a second engine and not a second queue in front of requests.

So there is one number here, B, and it applies to background work only. Request
work takes no permit: the physical pool and the existing request-ownership limit
already bound it, and a semaphore on top of those only added a queue whose
protected resource nobody could name. B is a ceiling on background occupancy. It
is not a reservation, and it promises neither role a minimum number of
connections.

A permit is taken before the session opens and returned only after rollback,
close and drain finish, so a cancelled body cannot leave a checkout behind a
released permit. Permits belong to a session, never to a task: a helper handed
an existing session takes nothing, and a child task that opens its own session
takes its own permit instead of inheriting one.
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal

from app.services.common import session_cleanup

logger = logging.getLogger(__name__)

DbWorkRole = Literal["foreground", "background"]
ROLES: tuple[DbWorkRole, ...] = ("foreground", "background")

# The running context classifies the work. Request work is the default because
# it is the larger and more varied set; the few fixed loops declare themselves
# background once, at their entry point. This is a classification, not an
# inherited right to execute: a child task that opens its own session asks for
# its own permit and waits for it like anyone else.
_role: ContextVar[DbWorkRole] = ContextVar("db_work_role", default="foreground")


def current_role() -> DbWorkRole:
    return _role.get()


@contextmanager
def use_role(role: DbWorkRole):
    if role not in ROLES:
        raise ValueError("unknown db work role")
    token = _role.set(role)
    try:
        yield
    finally:
        _role.reset(token)


def adopt_role(role: DbWorkRole) -> None:
    """Claim a role for the rest of this task's own context copy."""
    if role not in ROLES:
        raise ValueError("unknown db work role")
    _role.set(role)


class DbWorkBudget:
    """One ceiling on concurrent background DB work. Waiting is the contract."""

    def __init__(self, *, background: int):
        if type(background) is not int:
            raise ValueError("the background db work share must be an integer")
        if background < 1:
            raise ValueError("the background db work share must be at least one")
        self.limit = background
        self.active = 0
        self.waiting = 0
        self.max_observed = 0
        # A close that had to be recovered by an invalidate discarded a physical
        # connection. Counting it is how a wedged close can be told apart from
        # ordinary latency while a load run is happening.
        self.close_failed = 0
        self._loop = None
        self._semaphore: asyncio.Semaphore | None = None

    def _slot(self) -> asyncio.Semaphore:
        """A semaphore belongs to one event loop; a new loop gets a new one.

        The process runs a single loop, but a long-lived budget object must not
        hand a waiter from a finished loop to the next one. Counters are a
        different matter. An owner that outlived the old loop is still holding a
        physical connection, so its count carries over instead of being zeroed;
        zeroing it would report a connection as free while the driver still owns
        it. Waiters do not carry over, because a waiter parked on a finished loop
        can never be resumed. Two loops running at the same time are outside this
        contract: a carried owner releases the semaphore it acquired, not the new
        one, so the new loop's ceiling is not enforced against it.
        """
        loop = asyncio.get_running_loop()
        if self._loop is not loop:
            self._loop = loop
            self._semaphore = asyncio.Semaphore(self.limit)
            self.waiting = 0
        return self._semaphore

    @asynccontextmanager
    async def slot(self, role: DbWorkRole):
        if role not in ROLES:
            raise ValueError("unknown db work role")
        if role == "foreground":
            # Request work is not budgeted here. The physical pool decides when a
            # connection is available and request ownership decides how many
            # requests exist at all; a third queue in front of those protected
            # nothing and only moved the wait somewhere less observable.
            yield
            return
        semaphore = self._slot()
        self.waiting += 1
        try:
            await semaphore.acquire()
        finally:
            self.waiting -= 1
        self.active += 1
        self.max_observed = max(self.max_observed, self.active)
        try:
            yield
        finally:
            self.active -= 1
            semaphore.release()

    def snapshot(self) -> dict:
        """Report what the number is: a ceiling on background occupancy.

        The name says background_db_work because that is all it governs. Nothing
        here claims a reserved share of the pool for requests or for workers.
        """
        return {
            "background_db_work": {
                "limit": self.limit,
                "active": self.active,
                "waiting": self.waiting,
                "max_observed": self.max_observed,
            },
            # Cleanup failures belong to neither share: both roles discard the
            # connection the same way, so this is a process counter.
            "session_cleanup": {"close_failed": self.close_failed},
        }


_budget: DbWorkBudget | None = None


def background_limit(settings) -> int:
    """How many background DB operations may hold a connection at once.

    An HTTP process runs no fixed background task and a control process serves no
    request, so neither has a second role to protect and background work is
    capped only by the pool itself. A mixed process uses the configured ceiling,
    which must stay below the pool total so requests can still use that pool.
    Staying below the total is not a reservation for either side.
    """
    total = settings.db_pool_size + settings.db_max_overflow
    if settings.api_process_role in ("http", "control"):
        return total
    background = settings.db_background_max_connections
    if not 1 <= background < total:
        raise ValueError(
            "DB_BACKGROUND_MAX_CONNECTIONS must be at least 1 and stay below the "
            "pool total so requests can still use the pool"
        )
    return background


def install(budget: DbWorkBudget | None) -> None:
    global _budget
    _budget = budget


def budget() -> DbWorkBudget:
    global _budget
    if _budget is None:
        from app.config import get_settings

        _budget = DbWorkBudget(background=background_limit(get_settings()))
    return _budget


@asynccontextmanager
async def db_work_slot(role: DbWorkRole | None = None):
    async with budget().slot(role or current_role()):
        yield


@asynccontextmanager
async def db_work_session(role: DbWorkRole | None = None, session_factory=None):
    """Open one session; a background permit outlives close, not the body."""
    if session_factory is None:
        from app.db.session import AsyncSessionLocal

        session_factory = AsyncSessionLocal
    async with db_work_slot(role):
        session = session_factory()
        interrupted = False
        body_cancelled = False
        try:
            yield session
        except asyncio.CancelledError:
            body_cancelled = interrupted = True
            raise
        except TimeoutError:
            interrupted = True
            raise
        finally:
            # Not a bare shield: a shield keeps the close itself from being
            # cancelled but lets this task leave before the close finishes, which
            # is exactly how the permit used to come back early.
            await session_cleanup.drain(
                _close(session, interrupted=interrupted), cancelled=body_cancelled
            )


async def _close(session, *, interrupted: bool):
    from app.config import get_settings

    # The request path reports a recovered close failure rather than raising it:
    # a request that already committed should not become a 500 because its own
    # cleanup needed an invalidate. The connection is discarded either way.
    failure = await session_cleanup.close_session(
        session,
        interrupted=interrupted,
        timeout=get_settings().db_cleanup_timeout_seconds,
        propagate_failure=False,
    )
    if failure is not None:
        budget().close_failed += 1
        logger.warning("db_work.close_failed error_type=%s", type(failure).__name__)
