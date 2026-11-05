"""AsyncOpenAI 기반 OpenAI 호환 클라이언트.

gemini/grok/solar/openai 전부 base_url 스위칭으로 커버한다. 지금 이 클라이언트를 쓰는
곳은 통화 클립 선택뿐이다 — 대사는 chat-svc 가 만든다. 재시도는 0 이다. 타임아웃이
진짜 상한이어야 "시간 안에 못 고르면 무작위로 떨어진다"는 계약이 성립한다.
"""

import logging
from contextlib import asynccontextmanager
from typing import Any

import httpx
import openai
from openai import AsyncOpenAI

from app.config import Settings
from app.services.common.provider_capacity import get_provider_budget
from app.services.character_chat.llm.types import (
    REASONING_EFFORT_MODEL_DEFAULT,
    ChatCompletion,
    ChatCompletionRequest,
    ChatMessage,
    LLMError,
)

logger = logging.getLogger(__name__)


class OpenAICompatibleLLMError(LLMError):
    """공급자 호출 실패. 원인을 로그로 좇을 수 있게 상태 코드와 응답 앞부분을 함께 든다.

    메시지는 예전 그대로다(공급자 이름과 예외 종류). `provider_status_code` 는 HTTP 응답이
    있었을 때만, `provider_detail` 은 공급자 응답 본문(또는 SDK 오류 문구)의 앞 300자다.
    (`status_code`·`detail` 은 `DomainError` 의 응답 값이라 공급자 값과 이름을 나눈다.)
    """

    def __init__(
        self, message: str, *, status_code: int | None = None, detail: str | None = None
    ) -> None:
        super().__init__(message)
        self.provider_status_code = status_code
        self.provider_detail = detail[:300] if detail else None


def _to_messages(messages: list[ChatMessage]) -> list[dict[str, str]]:
    return [{"role": message.role, "content": message.content} for message in messages]


class AsyncOpenAICompatibleLLMClient:
    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        base_url: str | None = None,
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        error_label: str = "OpenAI-compatible API",
        reasoning_effort: str | None = None,
        capacity_settings: Settings | None = None,
        provider: str | None = None,
    ) -> None:
        if not api_key:
            raise ValueError(f"API key is required for {error_label}.")
        self._capacity_settings = capacity_settings
        self.model = model
        self.provider = provider
        self._error_label = error_label
        self._reasoning_effort = reasoning_effort
        self._client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout_seconds,
            max_retries=0 if capacity_settings is not None else max_retries,
        )

    @asynccontextmanager
    async def _admit(self, kwargs):
        if self._capacity_settings is None:
            yield
        else:
            async with get_provider_budget(self._capacity_settings).permit(kwargs):
                yield

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletion:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": _to_messages(request.messages),
        }
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature
        effort = (
            self._reasoning_effort
            if request.reasoning_effort is None
            else request.reasoning_effort
        )
        if effort is not None and effort != REASONING_EFFORT_MODEL_DEFAULT:
            kwargs["reasoning_effort"] = effort
        try:
            async with self._admit(kwargs):
                response = await self._client.chat.completions.create(**kwargs)
        except openai.OpenAIError as exc:
            raise OpenAICompatibleLLMError(
                f"{self._error_label} request failed: {type(exc).__name__}",
                status_code=getattr(exc, "status_code", None),
                detail=str(exc),
            ) from exc
        if not response.choices:
            raise OpenAICompatibleLLMError(
                f"{self._error_label} response did not include any choices."
            )
        message = response.choices[0].message
        usage = response.usage.model_dump() if response.usage is not None else None
        return ChatCompletion(
            content=message.content or "",
            model=response.model or self.model,
            usage=usage,
        )

class SystemOneChoiceClient:
    """OpenCode `/systemone` — jev 계열 전용.

    jev 는 글을 쓰지 않는다. 상황(`state`)과 선택지(`criteria`)를 받아 **선택지마다
    확률**을 돌려준다. chat completions 로 부르면 OpenCode 가 400
    (`ModelProtocolUnsupported`)으로 거절하므로 따로 둔다. 순위를 어떻게 만들지는
    호출부(clip_picker)가 정한다 — 여기서는 확률만 돌려준다.
    """

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        base_url: str,
        timeout_seconds: float,
        error_label: str = "systemone API",
        capacity_settings: Settings | None = None,
        provider: str | None = None,
    ) -> None:
        if not api_key:
            raise ValueError(f"API key is required for {error_label}.")
        self.model = model
        self.provider = provider
        self._error_label = error_label
        self._capacity_settings = capacity_settings
        self._url = base_url.rstrip("/") + "/systemone"
        # 턴마다 부르므로 연결을 이어 쓴다. 새 TLS 연결은 한국에서 0.25~0.3초쯤 더 든다.
        # httpx 기본은 쉬는 연결을 5초 뒤 닫는데, 통화 턴 사이는 대개 10~30초라 매번 새로
        # 맺고 있었다. 60초 쥐고 있는다 — 상대(Cloudflare)가 먼저 끊으면 httpx 가 다시 맺는다.
        self._http = httpx.AsyncClient(
            timeout=timeout_seconds,
            headers={"Authorization": f"Bearer {api_key}"},
            limits=httpx.Limits(keepalive_expiry=60.0),
        )

    @asynccontextmanager
    async def _admit(self, body: dict[str, Any]):
        if self._capacity_settings is None:
            yield
        else:
            # permit 은 받은 dict 에 max_completion_tokens 를 얹을 수 있다. jev 는 그 필드를
            # 모르므로 사본을 넘겨 크기 계산에만 쓰게 한다.
            async with get_provider_budget(self._capacity_settings).permit(dict(body)):
                yield

    async def choose(
        self, *, state: str, instructions: str, criteria: dict[str, str]
    ) -> dict[str, float]:
        """선택지 key → 확률."""
        body = {
            "model": self.model,
            "state": state,
            "questions": {
                "clip": {"type": "choice", "instructions": instructions, "criteria": criteria}
            },
        }
        try:
            async with self._admit(body):
                response = await self._http.post(self._url, json=body)
        except httpx.HTTPError as exc:
            raise OpenAICompatibleLLMError(
                f"{self._error_label} request failed: {type(exc).__name__}"
            ) from exc
        if response.status_code >= 400:
            raise OpenAICompatibleLLMError(
                f"{self._error_label} request failed: HTTP {response.status_code}",
                status_code=response.status_code,
                detail=response.text,
            )
        try:
            probabilities = response.json()["answers"]["clip"]["probabilities"]
            return {str(k): float(v) for k, v in probabilities.items()}
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise OpenAICompatibleLLMError(
                f"{self._error_label} response had no probabilities."
            ) from exc


def _provider_config(
    settings: Settings, provider: str
) -> tuple[str | None, str, str | None]:
    """(api_key, model, base_url)"""
    if provider == "gemini":
        return (settings.gemini_api_key, settings.gemini_model, settings.gemini_base_url)
    if provider == "grok":
        return (settings.xai_api_key, settings.grok_model, settings.xai_base_url)
    if provider == "solar":
        return (settings.solar_api_key, settings.solar_model, settings.upstage_base_url)
    if provider == "openai":
        return (settings.openai_api_key, settings.openai_model, settings.openai_base_url)
    if provider == "opencode":
        return (settings.opencode_api_key, settings.opencode_model, settings.opencode_base_url)
    return (None, "stub", None)


#: reasoning_effort 를 받지 않는 OpenAI 모델(생각하지 않는 모델). 이 모델에 그 인자를 보내면
#: 400 "Unrecognized request argument supplied: reasoning_effort" 로 즉시 거절된다.
_OPENAI_NO_REASONING_PREFIXES = ("gpt-4", "gpt-3.5", "chatgpt-4o")


def _accepts_reasoning_effort(provider: str, model: str) -> bool:
    return not (provider == "openai" and model.startswith(_OPENAI_NO_REASONING_PREFIXES))


def build_clip_pick_llm_client(
    settings: Settings,
) -> AsyncOpenAICompatibleLLMClient | SystemOneChoiceClient | None:
    """통화 클립 선택용. 후보 가운데 하나를 고르는 분류라 작은 모델을 붙인다.

    키가 없거나 꺼져 있으면 None 이고, 호출부는 무작위 선택으로 떨어진다.
    """
    if not settings.clip_pick_enabled:
        return None
    provider = settings.clip_pick_llm_provider
    api_key, model, base_url = _provider_config(settings, provider)
    model = settings.clip_pick_llm_model or model
    effort = settings.clip_pick_reasoning_effort
    # 기본값("none")은 flash 계열의 생각을 끄려고 둔 것이다. 생각하지 않는 OpenAI 모델
    # (dev 의 gpt-4.1-nano)에 그대로 보내면 매 호출이 400 으로 거절돼 규칙 폴백만 돈다.
    if not _accepts_reasoning_effort(provider, model):
        effort = None
    if not api_key:
        logger.warning(
            "clip pick LLM unavailable: provider=%s (api key missing) — 무작위 선택으로 대체",
            provider,
        )
        return None
    if provider == "opencode":
        return SystemOneChoiceClient(
            api_key=api_key,
            model=model,
            base_url=base_url or settings.opencode_base_url,
            timeout_seconds=settings.clip_pick_timeout_seconds,
            error_label=f"{provider} clip pick API",
            capacity_settings=settings,
            provider=provider,
        )
    return AsyncOpenAICompatibleLLMClient(
        api_key=api_key,
        model=model,
        base_url=base_url,
        timeout_seconds=settings.clip_pick_timeout_seconds,
        max_retries=0,
        reasoning_effort=effort,
        error_label=f"{provider} clip pick API",
        capacity_settings=settings,
        provider=provider,
    )

