# Ported from character-chat-poc src/character_chat_poc/ports/llm.py (2026-07-15) — stream 필드 제거 외 계약 유지.
from dataclasses import dataclass
from typing import Any, Literal
from app.errors import UpstreamFailure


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


class LLMError(UpstreamFailure, RuntimeError):
    """포트 레벨 LLM 실패 베이스 — 어댑터 에러는 이를 상속한다. HTTP 에 닿으면 502."""

    code = "LLM_FAILED"
    default_message = "모델 호출에 실패했습니다."

    def __init__(self, message: str | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        if message is not None:
            # 공급자 원문은 로그(`str(exc)`)에만 둔다. 응답 문장은 `default_message` 다.
            self.args = (message,)

    def __str__(self) -> str:
        return str(self.args[0]) if self.args else self.message

