from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from app.errors import UpstreamFailure
from app.services.character import chat_svc_limits as limits
from app.errors import ReasonedError
from app.services.chat_stream.types import GenerationExecutionMode

MAX_BATCH_REFERENCES = limits.MAX_BATCH_ITEMS
MAX_BATCH_REQUEST_BYTES = 64 * 1024
MAX_BATCH_RESPONSE_BYTES = 1024 * 1024
MAX_BATCH_ITEM_BYTES = 48 * 1024


class ChatSvcBatchError(ReasonedError, UpstreamFailure, RuntimeError):
    """chat-svc 생성 결과 묶음 조회가 실패했다. 호출자(이력 조회·복구)가 잡아 저마다 바꾼다."""

    code = "CHAT_SVC_BATCH_FAILED"


class ChatSvcBatchUnavailable(ChatSvcBatchError):
    pass


class ChatSvcBatchTooLarge(ChatSvcBatchError):
    pass


class ChatSvcBatchInvalid(ChatSvcBatchError):
    pass


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON constant: {value}")


@dataclass(frozen=True, slots=True)
class GenerationReference:
    run_id: str
    client_message_id: str
    generation_job_id: str
    attempt: int
    terminal_event_id: int
    execution_mode: GenerationExecutionMode

    def __post_init__(self) -> None:
        strings = (self.run_id, self.client_message_id, self.generation_job_id)
        if any(not isinstance(value, str) or not value or len(value) > 128 for value in strings):
            raise ValueError("generation reference strings must contain 1-128 characters")
        if type(self.attempt) is not int or not 0 < self.attempt <= 2**31 - 1:
            raise ValueError("generation attempt must be a positive 32-bit integer")
        if (
            type(self.terminal_event_id) is not int
            or not 0 < self.terminal_event_id <= 2**63 - 1
        ):
            raise ValueError("terminal event id must be a positive 64-bit integer")
        if not isinstance(self.execution_mode, GenerationExecutionMode):
            raise ValueError("execution mode must be canonical")

    def to_wire(self) -> dict[str, object]:
        return {
            "runId": self.run_id,
            "clientMessageId": self.client_message_id,
            "generationJobId": self.generation_job_id,
            "attempt": self.attempt,
            "terminalEventId": self.terminal_event_id,
            "executionMode": self.execution_mode.value,
        }


@dataclass(frozen=True, slots=True)
class CanonicalGenerationResult:
    reference: GenerationReference
    body: Mapping[str, object]


def encode_batch_request(references: tuple[GenerationReference, ...]) -> bytes:
    if not references or len(references) > MAX_BATCH_REFERENCES:
        raise ChatSvcBatchInvalid("batch must contain 1-20 references")
    if len(set(references)) != len(references):
        raise ChatSvcBatchInvalid("batch references must be unique")
    encoded = json.dumps(
        {"references": [reference.to_wire() for reference in references]},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(encoded) > MAX_BATCH_REQUEST_BYTES:
        raise ChatSvcBatchTooLarge("batch request exceeds byte limit")
    return encoded


def decode_batch_response(
    payload: bytes, references: tuple[GenerationReference, ...]
) -> tuple[CanonicalGenerationResult, ...]:
    try:
        decoded = json.loads(payload, parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise ChatSvcBatchInvalid("batch response is not valid JSON") from exc
    if not isinstance(decoded, dict) or set(decoded) != {"results"}:
        raise ChatSvcBatchInvalid("batch response envelope is invalid")
    results = decoded["results"]
    if not isinstance(results, list) or len(results) != len(references):
        raise ChatSvcBatchInvalid("batch response count is invalid")
    return tuple(
        CanonicalGenerationResult(reference, _decode_result(body, reference))
        for reference, body in zip(references, results, strict=True)
    )


def _decode_result(body: object, reference: GenerationReference) -> Mapping[str, object]:
    if not isinstance(body, dict):
        raise ChatSvcBatchInvalid("batch result must be an object")
    required = {
        "runId",
        "clientMessageId",
        "generationJobId",
        "turnNo",
        "attempt",
        "executionMode",
        "status",
        "userMessage",
        "terminal",
    }
    if set(body) != required:
        raise ChatSvcBatchInvalid("batch result fields are invalid")
    terminal = body.get("terminal")
    if not isinstance(terminal, dict) or set(terminal) != {
        "eventId",
        "eventType",
        "occurredAt",
        "data",
    }:
        raise ChatSvcBatchInvalid("batch terminal fields are incomplete")
    turn_no = body.get("turnNo")
    if isinstance(turn_no, bool) or not isinstance(turn_no, int) or turn_no < 0:
        raise ChatSvcBatchInvalid("batch turn number is invalid")
    attempt = body.get("attempt")
    event_id = terminal.get("eventId")
    if (
        isinstance(attempt, bool)
        or not isinstance(attempt, int)
        or isinstance(event_id, bool)
        or not isinstance(event_id, int)
    ):
        raise ChatSvcBatchInvalid("batch result identity types are invalid")
    if body.get("userMessage") is not None and not isinstance(body.get("userMessage"), str):
        raise ChatSvcBatchInvalid("batch user message is invalid")
    if not isinstance(terminal.get("occurredAt"), str) or not isinstance(
        terminal.get("data"), dict
    ):
        raise ChatSvcBatchInvalid("batch terminal payload is invalid")
    if (
        body.get("runId") != reference.run_id
        or body.get("clientMessageId") != reference.client_message_id
        or body.get("generationJobId") != reference.generation_job_id
        or body.get("attempt") != reference.attempt
        or body.get("executionMode") != reference.execution_mode.value
        or terminal.get("eventId") != reference.terminal_event_id
    ):
        raise ChatSvcBatchInvalid("batch result identity conflicts with request")
    ready = body.get("status") == "ready" and terminal.get("eventType") == "output_ready"
    data = terminal["data"]
    committed_failure = (
        body.get("status") == "failed" and terminal.get("eventType") == "failed"
        and type(data.get("committedTurnNo")) is int
        and data["committedTurnNo"] == turn_no
        and isinstance(data.get("segments"), list) and bool(data["segments"])
        and isinstance(data.get("errorCode"), str) and bool(data["errorCode"])
        and type(data.get("retryable")) is bool
    )
    if not (ready or committed_failure):
        raise ChatSvcBatchInvalid("batch result has no committed dialogue")
    if len(
        json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ) > MAX_BATCH_ITEM_BYTES:
        raise ChatSvcBatchTooLarge("batch result item exceeds byte limit")
    return _freeze(body)


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value
