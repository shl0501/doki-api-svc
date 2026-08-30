from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

import httpx

from app.config import get_settings
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.persistence import (
    TerminalPersistenceOutcome,
    persist_accepted,
    persist_ignored_cursor,
    persist_terminal,
)
from app.services.chat_stream.sse import iter_sse_frames, normalize_public_frame
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    RelayContractState,
    StreamOperationKind,
    StreamTurnStatus,
)
from app.services.chat_stream.upstream import (
    ChatStreamUnavailable,
    ChatSvcUpstream,
    is_temporary_chat_stream_status,
)


logger = logging.getLogger(__name__)
_TERMINAL_STATUSES = frozenset(
    {StreamTurnStatus.COMPLETED, StreamTurnStatus.FAILED}
)


@dataclass(frozen=True, slots=True)
class _RecoveryTurn:
    id: str
    member_id: int
    chat_svc_run_id: str | None
    generation_job_id: str | None
    generation_attempt: int
    execution_mode: GenerationExecutionMode | None
    status: StreamTurnStatus
    last_event_id: int
    user_message: str
    client_message_id: str
    operation_kind: StreamOperationKind


@dataclass(frozen=True, slots=True)
class _RecoveryAttempt:
    terminal: bool
    retry: bool
    status_code: int | None = None


class ChatStreamRecovery:
    def __init__(
        self,
        *,
        session_factory,
        upstream: ChatSvcUpstream,
        frame_handler=None,
        settings_factory=get_settings,
    ):
        self._session_factory = session_factory
        self._upstream = upstream
        self._settings_factory = settings_factory
        self._settings = settings_factory()
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._recovery_slots = asyncio.Semaphore(
            self._settings.chat_stream_max_concurrent_recoveries
        )
        self._shutting_down = False

    @property
    def active_turn_ids(self) -> frozenset[str]:
        return frozenset(self._tasks)

    def schedule(self, turn_id: str) -> None:
        if self._shutting_down or turn_id in self._tasks:
            return

        task = asyncio.create_task(
            self._run(turn_id), name=f"chat-stream-recovery:{turn_id}"
        )
        self._tasks[turn_id] = task
        task.add_done_callback(
            lambda completed, turn_id=turn_id: self._task_done(turn_id, completed)
        )

    async def start_unfinished(self) -> None:
        async with self._session_factory() as db:
            turns = await ChatStreamLedger.unfinished_worker(db)
            turn_ids = [turn.id for turn in turns]

        for turn_id in turn_ids:
            self.schedule(turn_id)

    async def shutdown(self) -> None:
        self._shutting_down = True
        retained = tuple(self._tasks.items())
        if not retained:
            return

        tasks = tuple(task for _, task in retained)
        _, pending = await asyncio.wait(
            tasks,
            timeout=self._settings.chat_stream_shutdown_grace_seconds,
        )
        for task in pending:
            task.cancel()

        for turn_id, task in retained:
            if self._tasks.get(turn_id) is task:
                del self._tasks[turn_id]

    async def _run(self, turn_id: str) -> None:
        acquired = False
        try:
            await self._recovery_slots.acquire()
            acquired = True

            while not self._shutting_down:
                turn: _RecoveryTurn | None = None
                try:
                    async with asyncio.timeout(
                        self._settings.chat_stream_recovery_timeout_seconds
                    ):
                        turn = await self._load_turn(turn_id)
                        if turn is None or turn.status in _TERMINAL_STATUSES:
                            return
                        if turn.chat_svc_run_id is None:
                            self._log_error(turn_id, "RUN_ID_MISSING", turn)
                            return
                        self._log_event("start", turn)
                        terminal = await self._recover_attempt(turn)
                except ChatStreamUnavailable:
                    self._log_error(turn_id, "UPSTREAM_UNAVAILABLE", turn)
                    await self._retry_delay()
                    continue
                except TimeoutError:
                    self._log_error(turn_id, "RECOVERY_TIMEOUT", turn)
                    await self._retry_delay()
                    continue
                except httpx.TimeoutException:
                    self._log_error(turn_id, "UPSTREAM_TIMEOUT", turn)
                    await self._retry_delay()
                    continue
                except asyncio.CancelledError:
                    raise
                except Exception:
                    self._log_error(turn_id, "RECOVERY_FAILED", turn)
                    return

                if terminal.terminal or not terminal.retry:
                    if terminal.terminal:
                        self._log_event("success", turn)
                    else:
                        self._log_event(
                            "failure",
                            turn,
                            error_code="UPSTREAM_HTTP_NONRETRYABLE",
                            status_code=terminal.status_code,
                        )
                    return
                await self._retry_delay()
        finally:
            if acquired:
                self._recovery_slots.release()

    async def _load_turn(self, turn_id: str) -> _RecoveryTurn | None:
        async with self._session_factory() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            if turn is None:
                return None
            raw_mode = getattr(turn, "execution_mode", None)
            if raw_mode is None:
                mode = None
            else:
                mode = GenerationExecutionMode(raw_mode)
            if mode != GenerationExecutionMode.WORKER:
                return None
            return _RecoveryTurn(
                id=turn.id,
                member_id=turn.member_id,
                chat_svc_run_id=turn.chat_svc_run_id,
                generation_job_id=turn.generation_job_id,
                generation_attempt=getattr(turn, "generation_attempt", 0),
                execution_mode=mode,
                status=StreamTurnStatus(turn.status),
                last_event_id=turn.last_event_id,
                user_message=turn.user_message,
                client_message_id=turn.client_message_id,
                operation_kind=StreamOperationKind(turn.operation_kind),
            )

    async def _recover_attempt(self, turn: _RecoveryTurn) -> _RecoveryAttempt:
        managed = None
        try:
            managed = await self._upstream.open_events(
                member_id=turn.member_id,
                run_id=turn.chat_svc_run_id,
                last_event_id=turn.last_event_id,
            )

            response = managed.response
            status_code = getattr(response, "status_code", 200)
            if not 200 <= status_code < 300:
                if not is_temporary_chat_stream_status(status_code):
                    self._log_error(turn.id, "UPSTREAM_HTTP_NONRETRYABLE", turn)
                    return _RecoveryAttempt(
                        terminal=False, retry=False, status_code=status_code
                    )
                self._log_error(turn.id, "UPSTREAM_HTTP_RETRYABLE", turn)
                return _RecoveryAttempt(
                    terminal=False, retry=True, status_code=status_code
                )

            contract = RelayContractState(
                generation_job_id=turn.generation_job_id,
                attempt=turn.generation_attempt,
                execution_mode=turn.execution_mode,
                last_event_id=turn.last_event_id,
                operation_kind=turn.operation_kind,
            )
            async for frame in iter_sse_frames(
                response.aiter_raw(),
                max_frame_bytes=self._settings.chat_stream_max_frame_bytes,
            ):
                normalized = normalize_public_frame(frame, contract)
                if normalized.ignored:
                    await persist_ignored_cursor(
                        self._session_factory, turn.id, normalized
                    )
                    continue
                if normalized.event == "accepted":
                    await persist_accepted(
                        self._session_factory, turn.id, normalized
                    )
                elif normalized.terminal:
                    persistence_outcome = await persist_terminal(
                        self._session_factory, turn.id, normalized
                    )
                    if persistence_outcome is not TerminalPersistenceOutcome.REJECTED:
                        return _RecoveryAttempt(terminal=True, retry=False)
            return _RecoveryAttempt(terminal=False, retry=True)
        finally:
            if managed is not None:
                await managed.aclose()

    async def _retry_delay(self) -> None:
        await asyncio.sleep(self._settings.chat_stream_recovery_retry_seconds)

    @staticmethod
    def _log_error(
        turn_id: str,
        error_code: str,
        turn: _RecoveryTurn | None = None,
    ) -> None:
        extra = {"turn_id": turn_id, "error_code": error_code}
        if turn is not None:
            extra.update(
                {
                    "member_id": turn.member_id,
                    "run_id": turn.chat_svc_run_id,
                }
            )
        logger.warning("chat stream recovery failure", extra=extra)

    @staticmethod
    def _log_event(
        event: str,
        turn: _RecoveryTurn,
        *,
        error_code: str | None = None,
        status_code: int | None = None,
    ) -> None:
        extra: dict[str, object] = {
            "turn_id": turn.id,
            "member_id": turn.member_id,
            "run_id": turn.chat_svc_run_id,
            "generation_job_id": turn.generation_job_id,
            "status": turn.status.value,
        }
        if error_code is not None:
            extra["error_code"] = error_code
        if status_code is not None:
            extra["status_code"] = status_code
        logger.info("chat stream recovery %s", event, extra=extra)

    def _task_done(self, turn_id: str, task: asyncio.Task[None]) -> None:
        if self._tasks.get(turn_id) is task:
            del self._tasks[turn_id]
        try:
            task.result()
        except asyncio.CancelledError:
            return
        except Exception:
            self._log_error(turn_id, "RECOVERY_TASK_FAILED")
