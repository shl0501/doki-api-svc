from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.errors import ReasonedError
from app.models.chatting.chat_stream_turn import (  # noqa: F401 — 스트림 도메인 공용 어휘 re-export
    GenerationExecutionMode,
    StreamOperationKind,
    StreamTurnStatus,
)


class OpeningSource(StrEnum):
    GENERATED = "generated"
    FALLBACK = "fallback"
    PINNED = "pinned"


TERMINAL_STREAM_EVENTS = frozenset({"output_ready", "failed"})


@dataclass(frozen=True, slots=True)
class ParsedSSEFrame:
    raw: bytes
    event: str | None
    event_id: int | None
    data: dict[str, Any] | None
    # False means an explicit id field was present but was not a safe signed
    # BigInteger cursor. Missing ids remain valid for ephemeral frames.
    event_id_valid: bool = True


@dataclass(frozen=True, slots=True)
class NormalizedStreamFrame:
    raw: bytes
    event: str | None
    event_id: int | None
    generation_job_id: str | None
    attempt: int | None
    data: dict[str, object] | None
    terminal: bool = False
    ignored: bool = False
    run_event: dict[str, object] | None = None


@dataclass(slots=True)
class RelayContractState:
    generation_job_id: str | None
    attempt: int
    execution_mode: GenerationExecutionMode | None
    last_event_id: int
    terminal: bool = False
    allow_next_attempt: bool = False
    operation_kind: StreamOperationKind = StreamOperationKind.MESSAGE
    # 이 턴의 번호. 알면 다른 턴의 프레임은 중계하지 않는다. run 단위 재생은 run 전체를
    # 처음부터 흘리므로, 그대로 두면 오프닝(turnNo=0)이 이 턴의 첫 업무 이벤트 자리를
    # 차지해 계약 검사에서 죽는다. 모르면(None) 예전처럼 프레임을 가리지 않는다.
    expected_turn_no: int | None = None
    # 이 중계가 run 단위 재생(GET)인가. 재생은 run 전체를 흘리므로 다른 턴과 다른
    # 시도의 프레임이 정상적으로 섞여 온다. 라이브 중계는 이 턴의 시도만 온다 —
    # 잡이 다르면 위반이다(예전 계약 유지).
    replay: bool = False


class UpstreamProtocolError(ReasonedError, ValueError):
    """chat-svc 스트림이 계약에 없는 모양을 보냈다. 응답 전이면 502 `{code, retryable: true}`.

    응답을 시작한 뒤(SSE 본문 중)에는 중계가 로그만 남기고 연결을 닫는다. 이유(생성 인자)는
    로그에만 남는다.
    """

    status_code = 502
    code = "UPSTREAM_PROTOCOL_ERROR"
    detail_form = "object"
    fixed_extra = {"retryable": True}
