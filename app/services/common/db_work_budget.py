"""Split one connection pool between request work and fixed background work.

The pool is a single physical budget, so a saturated background stage used to
leave a request waiting for a connection that only a worker could release, and
the reverse. This splits the same `pool_size + max_overflow` total into a
foreground share and a background share without adding a second engine or
raising the database's connection total.

A permit is taken before the session opens and returned only after rollback,
close and drain finish, so a cancelled body cannot leave a checkout behind a
released permit. Permits belong to a session, never to a task: a helper handed
an existing session takes nothing, and a child task that opens its own session
takes its own permit instead of inheriting one.
"""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal

DbWorkRole = Literal["foreground", "background"]
ROLES: tuple[DbWorkRole, ...] = ("foreground", "background")

# The running context decides the role, and every session still takes a permit.
# Request work is the default because it is the larger and more varied set; the
# few fixed loops declare themselves background once, at their entry point.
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
    """Two shares of one pool. Waiting is the contract; there is no new 503."""

    def __init__(self, *, foreground: int, background: int):
        if type(foreground) is not int or type(background) is not int:
            raise ValueError("db work budget shares must be integers")
        if foreground < 0 or background < 0 or foreground + background < 1:
            raise ValueError("db work budget shares must be nonnegative and nonzero in total")
        self.limits = {"foreground": foreground, "background": background}
        self.active = {"foreground": 0, "background": 0}
        self.waiting = {"foreground": 0, "background": 0}
        self.max_observed = {"foreground": 0, "background": 0}
        self._loop = None
        self._semaphores: dict = {}

    def _slots(self):
        """Semaphores belong to one event loop; a new loop starts a new count.

        The process runs a single loop, but a long-lived budget object must not
        hand a waiter from a finished loop to the next one.
        """
        loop = asyncio.get_running_loop()
        if self._loop is not loop:
            self._loop = loop
            self._semaphores = {
                role: asyncio.Semaphore(limit) if limit else None
                for role, limit in self.limits.items()
            }
            for counter in (self.active, self.waiting, self.max_observed):
                for role in counter:
                    counter[role] = 0
        return self._semaphores

    @property
    def total(self) -> int:
        return self.limits["foreground"] + self.limits["background"]

    @asynccontextmanager
    async def slot(self, role: DbWorkRole):
        if role not in self.limits:
            raise ValueError("unknown db work role")
        if not self.limits[role]:
            # A single-role process owns the whole pool under its own role, so
            # stray work of the other kind waits there instead of failing.
            role = "foreground" if role == "background" else "background"
        semaphore = self._slots()[role]
        if semaphore is None:
            raise ValueError(f"this process holds no {role} database share")
        self.waiting[role] += 1
        try:
            await semaphore.acquire()
        finally:
            self.waiting[role] -= 1
        self.active[role] += 1
        self.max_observed[role] = max(self.max_observed[role], self.active[role])
        try:
            yield
        finally:
            self.active[role] -= 1
            semaphore.release()

    def snapshot(self) -> dict:
        return {
            "limits": dict(self.limits),
            "active": dict(self.active),
            "waiting": dict(self.waiting),
            "max_observed": dict(self.max_observed),
            "total": self.total,
        }


_budget: DbWorkBudget | None = None


def shares(settings) -> dict:
    """Derive each role's share from the single pool total and the process role.

    An HTTP process runs no fixed background task and a control process serves no
    request, so each of those owns the whole pool for its own role. Only a mixed
    process splits, and its split must leave both sides able to run.
    """
    total = settings.db_pool_size + settings.db_max_overflow
    if settings.api_process_role == "http":
        return {"foreground": total, "background": 0}
    if settings.api_process_role == "control":
        return {"foreground": 0, "background": total}
    background = settings.db_background_max_connections
    if not 1 <= background < total:
        raise ValueError(
            "DB_BACKGROUND_MAX_CONNECTIONS must leave both roles a share of the pool"
        )
    return {"foreground": total - background, "background": background}


def install(budget: DbWorkBudget | None) -> None:
    global _budget
    _budget = budget


def budget() -> DbWorkBudget:
    global _budget
    if _budget is None:
        from app.config import get_settings

        _budget = DbWorkBudget(**shares(get_settings()))
    return _budget


@asynccontextmanager
async def db_work_slot(role: DbWorkRole | None = None):
    async with budget().slot(role or current_role()):
        yield


@asynccontextmanager
async def db_work_session(role: DbWorkRole | None = None, session_factory=None):
    """Open one budgeted session; the permit outlives close, not the body."""
    if session_factory is None:
        from app.db.session import AsyncSessionLocal

        session_factory = AsyncSessionLocal
    async with db_work_slot(role):
        session = session_factory()
        try:
            yield session
        finally:
            await asyncio.shield(_close(session))


async def _close(session):
    try:
        await session.close()
    except Exception:
        # A connection that cannot be closed cleanly must not be returned to the
        # pool while its permit is released; drop it instead.
        await session.invalidate()
