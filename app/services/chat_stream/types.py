from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class StreamTurnStatus(StrEnum):
    PENDING = "pending"
    STREAMING = "streaming"
    COMPLETED = "completed"
    FAILED = "failed"


class GenerationExecutionMode(StrEnum):
    WORKER = "worker"
    INLINE = "inline"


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
