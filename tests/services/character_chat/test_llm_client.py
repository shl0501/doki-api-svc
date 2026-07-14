import pytest

from app.config import Settings
from app.services.character_chat.llm.client import (
    AsyncOpenAICompatibleLLMClient,
    StubLLMClient,
    build_chat_llm_client,
    build_planner_llm_client,
)
from app.services.character_chat.llm.types import ChatCompletionRequest, ChatMessage


def _settings(**overrides) -> Settings:
    return Settings(_env_file=None, **overrides)


async def test_stub_client_returns_deterministic_reply():
    client = StubLLMClient()
    result = await client.complete(
        ChatCompletionRequest(messages=[ChatMessage(role="user", content="hi")])
    )
    assert result.model == "stub"
    assert result.content


def test_build_chat_client_falls_back_to_stub_without_key():
    client = build_chat_llm_client(_settings(chat_llm_provider="gemini", gemini_api_key=None))
    assert isinstance(client, StubLLMClient)


def test_build_chat_client_uses_real_client_with_key():
    client = build_chat_llm_client(
        _settings(chat_llm_provider="gemini", gemini_api_key="test-key")
    )
    assert isinstance(client, AsyncOpenAICompatibleLLMClient)


def test_build_planner_client_none_without_key_or_disabled():
    assert build_planner_llm_client(_settings(xai_api_key=None)) is None
    assert (
        build_planner_llm_client(_settings(planner_enabled=False, xai_api_key="k")) is None
    )


def test_build_planner_client_pins_planner_model():
    client = build_planner_llm_client(_settings(xai_api_key="test-key"))
    assert isinstance(client, AsyncOpenAICompatibleLLMClient)
    assert client.model == "grok-4.20-0309-non-reasoning"
