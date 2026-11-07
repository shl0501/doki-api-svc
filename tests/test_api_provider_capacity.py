import asyncio
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.services.character_chat.llm import client as llm
from app.services.character_chat.llm.types import ChatCompletionRequest, ChatMessage


def settings(**kwargs):
    return Settings(_env_file=None, **kwargs)


def test_provider_enforcement_requires_explicit_confirmed_budget():
    with pytest.raises(ValidationError):
        settings(api_provider_capacity_mode="enforce")


async def test_clients_share_concurrency_and_release_on_disconnect(monkeypatch):
    entered = asyncio.Queue()
    release = asyncio.Event()
    opts = settings(api_provider_max_concurrent=1, api_provider_max_waiters=1, api_provider_wait_seconds=0.03)
    async def call(**kwargs):
        await entered.put(kwargs)
        await release.wait()
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))], model="fake", usage=None)
    sdk = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=call)))
    clients = [llm.AsyncOpenAICompatibleLLMClient(sdk=sdk, model="fake", capacity_settings=opts) for _ in range(2)]
    request = ChatCompletionRequest([ChatMessage("user", "hi")])
    first = asyncio.create_task(clients[0].complete(request))
    await asyncio.wait_for(entered.get(), 1)
    from app.services.common.capacity import CapacityExceeded
    with pytest.raises(CapacityExceeded):
        await clients[1].complete(request)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    assert (await clients[1].complete(request)).content == "ok"


class Result(BaseModel):
    value: str


async def test_rate_and_tokens_are_charged_before_actual_provider_start(monkeypatch):
    calls = []
    opts = settings(api_provider_capacity_mode="enforce", api_provider_rpm=1,
        api_provider_tpm=10000, api_provider_output_token_reserve=100,
        api_provider_wait_seconds=0.01)
    async def call(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))], model="fake", usage=None)
    sdk = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=call)))
    adapter = llm.AsyncOpenAICompatibleLLMClient(sdk=sdk, model="fake", capacity_settings=opts)
    request = ChatCompletionRequest([ChatMessage("user", "hi")])
    assert (await adapter.complete(request)).content == "ok"
    from app.services.common.capacity import CapacityExceeded
    with pytest.raises(CapacityExceeded):
        await adapter.complete(request)
    assert len(calls) == 1 and calls[0]["max_completion_tokens"] == 100


async def test_entry_point_builds_the_clip_pick_sdk_without_retries(monkeypatch):
    """재시도 0 — 시한이 진짜 상한이어야 시간 안에 못 고르면 무작위로 떨어진다."""
    import openai

    from app.clients import open_clients
    from app.config import Settings

    construction = []

    class _Sdk:
        def __init__(self, **kwargs):
            construction.append(kwargs)

        async def close(self):
            construction.append("closed")

    monkeypatch.setattr(openai, "AsyncOpenAI", _Sdk)
    opts = Settings(clip_pick_llm_provider="openai", openai_api_key="sk-test",
                    clip_pick_timeout_seconds=7.5)
    async with open_clients(opts, chat_stream=False) as clients:
        assert isinstance(clients.clip_pick_llm, llm.AsyncOpenAICompatibleLLMClient)
    assert construction[0]["max_retries"] == 0
    assert construction[0]["timeout"] == 7.5
    assert construction[-1] == "closed"


async def test_input_over_token_budget_never_reaches_provider(monkeypatch):
    opts = settings(api_provider_capacity_mode="enforce", api_provider_rpm=60,
        api_provider_tpm=100, api_provider_output_token_reserve=100)
    calls = []
    async def call(**kwargs):
        calls.append(kwargs)
    sdk = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=call)))
    adapter = llm.AsyncOpenAICompatibleLLMClient(sdk=sdk, model="fake", capacity_settings=opts)
    from app.services.common.capacity import CapacityExceeded
    with pytest.raises(CapacityExceeded):
        await adapter.complete(ChatCompletionRequest([ChatMessage("user", "x" * 200)]))
    assert not calls
