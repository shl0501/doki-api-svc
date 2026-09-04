"""chat-svc → Platform API 내부 endpoint: 터미널 생성 이벤트 반영.

SSE 중계는 이제 바이트만 흘려보낸다. 턴의 최종 결과(output_ready / failed)는
chat-svc 의 `terminal_delivery_jobs` outbox 워커가 이 endpoint 로 밀어 넣고, 여기서
`chat_stream_turn` 원장과 `chatting_history` 를 한 트랜잭션으로 적는다. 중계가 붙어
있었는지, 중간에 끊겼는지는 정합성과 무관해진다 — 정본은 outbox 다.

전달은 at-least-once 라 이 endpoint 는 `(userId, clientMessageId, eventId)` 에 대해
멱등이어야 한다. 같은 이벤트가 다시 오면 200 `replay`, 낡은 시도의 이벤트면 200
`obsolete` 로 이미 앞선 시도가 반영됐음을 확인한다.
"""

from __future__ import annotations

import hmac
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Header, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from app.config import get_settings
from app.db.session import AsyncSessionLocal
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.services.character import chat_svc
from app.services.chat_stream.ledger import (
    AttemptBindingOutcome,
    ChatStreamLedger,
    GenerationIdentityConflict,
    InvalidLedgerTransition,
)
from app.services.chat_stream.persistence import (
    InvalidTerminalEvent,
    TerminalPersistenceOutcome,
    persist_terminal,
)
from app.services.chat_stream.types import (
    TERMINAL_STREAM_EVENTS,
    GenerationExecutionMode,
    NormalizedStreamFrame,
    StreamOperationKind,
)


router = APIRouter(prefix="/internal/chat-stream", tags=["internal-chat-stream"])
logger = logging.getLogger(__name__)


class TerminalDeliveryBody(BaseModel):
    """chat-svc `terminal_delivery_body()` 와 키를 맞춘다."""

    model_config = ConfigDict(extra="ignore")

    user_id: str = Field(alias="userId", min_length=1)
    client_message_id: str = Field(alias="clientMessageId", min_length=1, max_length=128)
    generation_job_id: str = Field(alias="generationJobId", min_length=1)
    run_id: str | None = Field(default=None, alias="runId")
    turn_no: int = Field(alias="turnNo", ge=0)
    generation_attempt: int = Field(alias="generationAttempt", ge=1)
    execution_mode: GenerationExecutionMode = Field(alias="executionMode")
    event_id: int = Field(alias="eventId", ge=0)
    event_type: str = Field(alias="eventType")
    occurred_at: datetime | None = Field(default=None, alias="occurredAt")
    data: dict[str, Any]

    @field_validator("generation_job_id", "run_id", "user_id", mode="before")
    @classmethod
    def _stringify(cls, value: object) -> object:
        # outbox 는 DB 의 정수 id 를 그대로 실을 수 있다. 원장은 문자열로 비교한다.
        if isinstance(value, bool):
            return value
        if isinstance(value, int):
            return str(value)
        return value

    @field_validator("event_type")
    @classmethod
    def _terminal_only(cls, value: str) -> str:
        if value not in TERMINAL_STREAM_EVENTS:
            raise ValueError("eventType must be output_ready or failed")
        return value

    @field_validator("occurred_at")
    @classmethod
    def _timezone_required(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.utcoffset() is None:
            raise ValueError("occurredAt must include a timezone offset")
        return value


class TerminalDeliveryResponse(BaseModel):
    outcome: str


def _require_internal_token(token: str | None) -> None:
    expected = (get_settings().chat_svc_internal_token or "").strip()
    if not expected or token is None or not hmac.compare_digest(token.strip(), expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="internal token required",
        )


def _member_id(raw: str) -> int:
    try:
        return int(raw)
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail="userId must be an integer member id"
        ) from exc


def _frame(body: TerminalDeliveryBody) -> NormalizedStreamFrame:
    # 중계 정규화기(`normalize_public_frame`)가 만들던 모양과 같게 맞춘다. persist 는
    # `data` 의 generationJobId/attempt 는 안 보고 프레임 필드로 신원을 대조한다.
    data = {
        "generationJobId": body.generation_job_id,
        "turnNo": body.turn_no,
        "attempt": body.generation_attempt,
        **{
            k: v
            for k, v in body.data.items()
            if k not in ("generationJobId", "turnNo", "attempt")
        },
    }
    return NormalizedStreamFrame(
        raw=b"",
        event=body.event_type,
        event_id=body.event_id,
        generation_job_id=body.generation_job_id,
        attempt=body.generation_attempt,
        data=data,
        terminal=True,
    )


async def _resolve_turn(member_id: int, client_message_id: str) -> ChatStreamTurn:
    async with AsyncSessionLocal() as db:
        turn = await db.scalar(
            select(ChatStreamTurn).where(
                ChatStreamTurn.member_id == member_id,
                ChatStreamTurn.client_message_id == client_message_id,
            )
        )
    if turn is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="unknown chat stream turn"
        )
    return turn


async def _ensure_attempt_bound(
    turn: ChatStreamTurn, body: TerminalDeliveryBody
) -> AttemptBindingOutcome:
    """터미널이 중계보다 먼저 도착할 수 있다.

    중계가 accepted 를 적지 않으므로(순수 pass-through) 원장의 시도 신원은 여기서
    잡는다. 같은 신원이면 멱등, 새 시도면 원장이 허용하는 전이일 때만 붙는다.
    """
    async with AsyncSessionLocal() as db:
        try:
            outcome = await ChatStreamLedger.bind_terminal_attempt(
                db,
                turn_id=turn.id,
                event_id=body.event_id,
                generation_job_id=body.generation_job_id,
                attempt=body.generation_attempt,
                execution_mode=body.execution_mode,
                run_id=body.run_id,
            )
            await db.commit()
        except Exception:
            await db.rollback()
            raise
    return outcome


async def _attempt_binding_or_409(
    turn: ChatStreamTurn, body: TerminalDeliveryBody
) -> AttemptBindingOutcome:
    try:
        return await _ensure_attempt_bound(turn, body)
    except GenerationIdentityConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "GENERATION_IDENTITY_CONFLICT",
                "message": str(exc),
            },
        ) from exc


@router.post(
    "/turns/terminal",
    response_model=TerminalDeliveryResponse,
    responses={
        401: {"description": "internal token missing or wrong"},
        404: {"description": "turn unknown to the platform"},
        409: {"description": "generation identity or terminal conflict"},
        422: {"description": "payload cannot be converted into history"},
    },
)
async def apply_terminal(
    body: TerminalDeliveryBody,
    x_rqc_internal_token: str | None = Header(default=None, alias="X-RQC-Internal-Token"),
) -> TerminalDeliveryResponse:
    _require_internal_token(x_rqc_internal_token)
    member_id = _member_id(body.user_id)
    turn = await _resolve_turn(member_id, body.client_message_id.strip())
    binding_outcome = await _attempt_binding_or_409(turn, body)
    if binding_outcome is AttemptBindingOutcome.OBSOLETE:
        return TerminalDeliveryResponse(outcome="obsolete")
    occurred_at = body.occurred_at or datetime.now(UTC)

    try:
        outcome = await persist_terminal(
            AsyncSessionLocal,
            turn.id,
            _frame(body),
            occurred_at=occurred_at,
        )
    except InvalidTerminalEvent as exc:
        raise HTTPException(
            status_code=422,
            detail={"outcome": "rejected", "reason": str(exc)},
        ) from exc
    except InvalidLedgerTransition as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"outcome": "rejected", "reason": str(exc)},
        ) from exc

    projection_lag_ms = max(
        0,
        round((datetime.now(UTC) - occurred_at).total_seconds() * 1000),
    )
    log_extra = {
        "turn_id": turn.id,
        "member_id": member_id,
        "character_id": turn.character_id,
        "generation_job_id": body.generation_job_id,
        "attempt": body.generation_attempt,
        "execution_mode": body.execution_mode.value,
        "event_id": body.event_id,
        "event": body.event_type,
        "outcome": outcome.value,
        "projection_lag_ms": projection_lag_ms,
    }
    if outcome is TerminalPersistenceOutcome.REJECTED:
        # `persist_terminal` rechecks attempt/job identity while holding the row lock.
        # A newer attempt may therefore supersede the earlier binding classification.
        binding_outcome = await _attempt_binding_or_409(turn, body)
        if binding_outcome is AttemptBindingOutcome.OBSOLETE:
            return TerminalDeliveryResponse(outcome="obsolete")
        logger.info("chat stream terminal delivery rejected", extra=log_extra)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"outcome": "rejected"},
        )
    logger.info("chat stream terminal delivered", extra=log_extra)

    # 마지막 턴의 대사가 적혔으면 판을 정산한다. 기다리지 않는다 — 정산은 수십 초짜리
    # 4축 평가고, 여기 응답이 늦으면 outbox 워커가 재시도할 뿐 아무도 이득이 없다.
    run_id = turn.chat_svc_run_id or body.run_id
    if (
        outcome is TerminalPersistenceOutcome.NEW
        and body.event_type == "output_ready"
        and run_id
        and StreamOperationKind(turn.operation_kind) is StreamOperationKind.MESSAGE
    ):
        chat_svc.schedule_finalize(
            member_id, turn.character_id, run_id, turn_no=body.turn_no
        )
    return TerminalDeliveryResponse(outcome=outcome.value)
