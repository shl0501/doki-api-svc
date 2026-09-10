"""AsyncOpenAI 기반 OpenAI 호환 클라이언트 (poc openai_compatible.py의 async 재작성).

gemini/grok/solar/openai 전부 base_url 스위칭으로 커버. 키 부재 시 chat은 stub
폴백, planner는 None(→ DEFAULT_PLAN degrade). planner 클라이언트는 max_retries=0 —
타임아웃이 진짜 상한이어야 degrade 계약이 성립한다 (poc ADR-0005).
"""

import logging
from contextlib import asynccontextmanager
from typing import Any

import openai
import pydantic
from openai import AsyncOpenAI

from app.config import Settings
from app.services.common.provider_capacity import get_provider_budget
from app.services.character_chat.llm.types import (
    REASONING_EFFORT_MODEL_DEFAULT,
    ChatCompletion,
    ChatCompletionRequest,
    ChatMessage,
    LLMError,
    StructuredCompletionRequest,
    TSchema,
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

    async def complete_structured(
        self, request: StructuredCompletionRequest, schema: type[TSchema]
    ) -> TSchema:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": _to_messages(request.messages),
            "response_format": schema,
        }
        if request.temperature is not None:
            kwargs["temperature"] = request.temperature
        try:
            async with self._admit(kwargs):
                response = await self._client.chat.completions.parse(**kwargs)
        except (openai.OpenAIError, pydantic.ValidationError) as exc:
            raise OpenAICompatibleLLMError(
                f"{self._error_label} structured request failed: {type(exc).__name__}"
            ) from exc
        if not response.choices:
            raise OpenAICompatibleLLMError(
                f"{self._error_label} structured response did not include any choices."
            )
        message = response.choices[0].message
        if getattr(message, "refusal", None):
            raise OpenAICompatibleLLMError(f"{self._error_label} refused: {message.refusal}")
        if message.parsed is None:
            raise OpenAICompatibleLLMError(
                f"{self._error_label} structured response had no parsed content."
            )
        return message.parsed


class StubLLMClient:
    """키 없는 로컬 개발용 결정적 응답 — 배선 검증 전용."""

    async def complete(self, request: ChatCompletionRequest) -> ChatCompletion:
        return ChatCompletion(content="[stub] 응, 네 이야기 더 들려줘.", model="stub")

    async def complete_structured(
        self, request: StructuredCompletionRequest, schema: type[TSchema]
    ) -> TSchema:
        raise OpenAICompatibleLLMError("stub client does not support structured output")


def _provider_config(
    settings: Settings, provider: str
) -> tuple[str | None, str, str | None, str | None]:
    """(api_key, model, base_url, reasoning_effort)"""
    if provider == "gemini":
        return (
            settings.gemini_api_key,
            settings.gemini_model,
            settings.gemini_base_url,
            settings.gemini_reasoning_effort,
        )
    if provider == "grok":
        return (settings.xai_api_key, settings.grok_model, settings.xai_base_url, None)
    if provider == "solar":
        return (settings.solar_api_key, settings.solar_model, settings.upstage_base_url, None)
    if provider == "openai":
        return (settings.openai_api_key, settings.openai_model, settings.openai_base_url, None)
    return (None, "stub", None, None)


def build_chat_llm_client(settings: Settings) -> AsyncOpenAICompatibleLLMClient | StubLLMClient:
    provider = settings.chat_llm_provider
    api_key, model, base_url, effort = _provider_config(settings, provider)
    if not api_key:
        logger.warning(
            "chat LLM falling back to stub: provider=%s (api key missing)", provider
        )
        return StubLLMClient()
    return AsyncOpenAICompatibleLLMClient(
        api_key=api_key,
        model=model,
        base_url=base_url,
        error_label=f"{provider} chat API",
        reasoning_effort=effort,
    )


def build_clip_pick_llm_client(settings: Settings) -> AsyncOpenAICompatibleLLMClient | None:
    """통화 클립 선택용. 응답 생성과 분리해 훨씬 싼 모델을 붙인다.

    키가 없거나 꺼져 있으면 None 이고, 호출부는 무작위 선택으로 떨어진다.
    """
    if not settings.clip_pick_enabled:
        return None
    provider = settings.clip_pick_llm_provider
    api_key, model, base_url, _ = _provider_config(settings, provider)
    model = settings.clip_pick_llm_model or model
    # 생각 여부는 클립 선택 따로 정한다. 대화 응답과 같은 값을 쓰면 한쪽을 맞추는 순간
    # 다른 쪽이 틀어진다 — 응답은 생각이 필요하고 이 분류는 필요 없다.
    effort = settings.clip_pick_reasoning_effort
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


def build_planner_llm_client(settings: Settings) -> AsyncOpenAICompatibleLLMClient | None:
    if not settings.planner_enabled:
        return None
    provider = settings.planner_llm_provider
    api_key, model, base_url, _ = _provider_config(settings, provider)
    model = settings.planner_llm_model or model
    if not api_key:
        logger.warning(
            "planner LLM unavailable: provider=%s (api key missing) — DEFAULT_PLAN degrade",
            provider,
        )
        return None
    return AsyncOpenAICompatibleLLMClient(
        api_key=api_key,
        model=model,
        base_url=base_url,
        timeout_seconds=settings.planner_timeout_seconds,
        max_retries=0,
        error_label=f"{provider} planner API",
        capacity_settings=settings,
    )
