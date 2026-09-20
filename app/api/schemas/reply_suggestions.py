"""추천 답변의 public 계약 — 요청 body 와 응답 DTO.

라우트는 이 모델들을 응답 검증에 쓰지 않는다(라우트는 dict 를 그대로 직렬화한다). 여기 있는
이유는 계약을 한 곳에 적어 두기 위해서다 — OpenAPI 문서와 클라이언트 생성이 이 모양을 읽고,
모양이 바뀌면 이 파일의 diff 가 계약 변경의 근거가 된다. model 이름·프롬프트·점수·provider
오류 본문은 어떤 필드로도 노출하지 않는다.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SUGGESTION_COUNT = 3
MAX_SUGGESTION_LENGTH = 80
GENERATING_RETRY_AFTER_MS = 250

ReplySuggestionStatus = Literal[
    "not_requested", "generating", "ready", "disabled", "stale", "unavailable"
]
ReplySuggestionReasonCode = Literal[
    "TIMEOUT", "INVALID_OUTPUT", "PROVIDER_UNAVAILABLE", "CONTEXT_TOO_LARGE", "EXECUTION_LOST"
]


class ReplySuggestionRequest(BaseModel):
    """POST body. 빈 객체만 허용한다 — runId·userId·prompt·model 을 받지 않는다."""

    model_config = ConfigDict(extra="forbid")


class ReplySuggestionItem(BaseModel):
    id: str
    text: str = Field(min_length=1, max_length=MAX_SUGGESTION_LENGTH)


class ReplySuggestionsResponse(BaseModel):
    """POST·GET 공통 응답. basedOnTurnNo 는 소유권만 확인하고 upstream 을 안 부른 경우 None."""

    turnId: str
    runId: str
    basedOnTurnNo: int | None = Field(default=None, ge=0, le=2**31 - 1)
    status: ReplySuggestionStatus
    suggestionSetId: str | None = None
    suggestions: list[ReplySuggestionItem] = Field(default_factory=list)
    reasonCode: ReplySuggestionReasonCode | None = None
    retryAfterMs: int | None = Field(default=None, ge=0)

