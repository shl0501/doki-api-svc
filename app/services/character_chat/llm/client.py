"""AsyncOpenAI 기반 OpenAI 호환 클라이언트.

gemini/grok/solar/openai 전부 base_url 스위칭으로 커버한다. 지금 이 클라이언트를 쓰는
곳은 통화 클립 선택뿐이다 — 대사는 chat-svc 가 만든다. 재시도는 0 이다. 타임아웃이
진짜 상한이어야 "시간 안에 못 고르면 무작위로 떨어진다"는 계약이 성립한다.
"""

import logging
from contextlib import asynccontextmanager
from typing import Any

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
    pass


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
    ) -> None:
        if not api_key:
            raise ValueError(f"API key is required for {error_label}.")
        self._capacity_settings = capacity_settings
        self.model = model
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
                f"{self._error_label} request failed: {type(exc).__name__}"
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
    return (None, "stub", None)


#: reasoning_effort 를 받지 않는 OpenAI 모델(생각하지 않는 모델). 이 모델에 그 인자를 보내면
#: 400 "Unrecognized request argument supplied: reasoning_effort" 로 즉시 거절된다.
_OPENAI_NO_REASONING_PREFIXES = ("gpt-4", "gpt-3.5", "chatgpt-4o")


def _accepts_reasoning_effort(provider: str, model: str) -> bool:
    return not (provider == "openai" and model.startswith(_OPENAI_NO_REASONING_PREFIXES))


def build_clip_pick_llm_client(settings: Settings) -> AsyncOpenAICompatibleLLMClient | None:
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
    return AsyncOpenAICompatibleLLMClient(
        api_key=api_key,
        model=model,
        base_url=base_url,
        timeout_seconds=settings.clip_pick_timeout_seconds,
        max_retries=0,
        reasoning_effort=effort,
        error_label=f"{provider} clip pick API",
        capacity_settings=settings,
    )

