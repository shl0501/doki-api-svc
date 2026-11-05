"""중계 전에 `accepted` 접수를 원장에 적는다.

확인한 접수만 기록하고, 이력은 유한 결과만 만든다. 짧은 트랜잭션 래퍼가 DB 취소를 비운 뒤
연결을 돌려준다 — 응답을 잃어도 커밋한 접수는 되돌려지지 않는다.
"""

from __future__ import annotations

from app.services.chat_stream.admission import MessageBinding
from app.services.chat_stream.errors import ChatStreamRejected
from app.services.chat_stream.ledger import (
    ChatStreamLedger,
    GenerationIdentityConflict,
    InvalidLedgerTransition,
)
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    NormalizedStreamFrame,
    UpstreamProtocolError,
)
from app.services.common import admission_phases
from app.services.common.retry_after import RETRY_AFTER_SECONDS


async def record_stream_accepted(
    session_factory,
    binding: MessageBinding,
    frame: NormalizedStreamFrame,
    *,
    member_id: int | None,
    character_id: int | None,
    target_attempt: int,
) -> None:
    """접수가 이 요청이 보낸 시도와 맞으면 원장에 적는다. 어긋나면 `UpstreamProtocolError`."""
    if frame.attempt != target_attempt:
        raise UpstreamProtocolError("accepted does not match dispatched target attempt")
    if (
        binding.generation_job_id is not None
        and frame.attempt > binding.generation_attempt
        and (
            frame.generation_job_id != binding.generation_job_id
            or frame.data["executionMode"] != binding.execution_mode.value
        )
    ):
        raise UpstreamProtocolError("targeted retry changed generation identity")
    try:
        with admission_phases.phase("accepted_commit"):
            await _record_tx(
                session_factory, binding, frame,
                member_id=member_id, character_id=character_id,
            )
    except (GenerationIdentityConflict, InvalidLedgerTransition, ValueError) as exc:
        raise UpstreamProtocolError(
            "accepted receipt conflicts with current attempt"
        ) from exc


async def _record_tx(session_factory, binding, frame, *, member_id, character_id):
    from app.services.conversation import finalization
    from app.services.conversation.finalization_worker import _session

    async with admission_phases.db_session(
        _session(session_factory), phase_name="record_accepted"
    ) as db:
        turn = await ChatStreamLedger.lock_terminal(db, turn_id=binding.turn_id)
        if turn is None or (
            turn.member_id,
            turn.character_id,
            turn.chat_svc_run_id,
        ) != (
            member_id,
            character_id,
            binding.run_id,
        ):
            raise UpstreamProtocolError("accepted receipt ownership conflicts")
        if turn.generation_attempt > frame.attempt and (
            turn.generation_job_id == frame.generation_job_id
            and turn.execution_mode == frame.data["executionMode"]
        ):
            raise ChatStreamRejected(
                409,
                "GENERATION_IN_PROGRESS",
                retryable=True,
                headers={"Retry-After": RETRY_AFTER_SECONDS, "X-Chat-Turn-Id": binding.turn_id},
            )
        new_identity = (
            turn.generation_job_id,
            turn.generation_attempt,
            turn.execution_mode,
        ) != (
            frame.generation_job_id,
            frame.attempt,
            frame.data["executionMode"],
        )
        turn = await ChatStreamLedger.record_accepted(
            db,
            turn_id=turn.id,
            event_id=frame.event_id,
            generation_job_id=frame.generation_job_id,
            attempt=frame.attempt,
            execution_mode=GenerationExecutionMode(frame.data["executionMode"]),
        )
        if new_identity:
            await finalization.request_terminal_check(
                db, turn=turn, turn_no=frame.data["turnNo"]
            )
        await db.commit()
