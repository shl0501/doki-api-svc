# Ported from character-chat-poc src/character_chat_poc/ports/llm.py (2026-07-15) — stream 필드 제거 외 계약 유지.
from dataclasses import dataclass
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

ChatRole = Literal["system", "user", "assistant"]

# 라우팅 sentinel: "파라미터를 아예 보내지 말 것"(모델 기본 thinking).
# None은 "오버라이드 없음 → 어댑터 생성자 값" — 셋은 서로 다른 상태다.
REASONING_EFFORT_MODEL_DEFAULT = "model_default"


@dataclass(frozen=True)
class ChatMessage:
    role: ChatRole
    content: str


@dataclass(frozen=True)
class ChatCompletionRequest:
    messages: list[ChatMessage]
    temperature: float | None = None
    reasoning_effort: str | None = None


@dataclass(frozen=True)
class ChatCompletion:
    content: str
    model: str
    usage: dict[str, Any] | None = None


class LLMError(RuntimeError):
    """포트 레벨 LLM 실패 베이스 — 어댑터 에러는 이를 상속한다."""


TSchema = TypeVar("TSchema", bound=BaseModel)


@dataclass(frozen=True)
class StructuredCompletionRequest:
    messages: list[ChatMessage]
    temperature: float | None = None
