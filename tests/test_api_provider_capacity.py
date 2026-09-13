import asyncio
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.services.character_chat.llm import client as llm
from app.services.character_chat.llm.types import ChatCompletionRequest, ChatMessage, StructuredCompletionRequest


def settings(**kwargs):
    return Settings(_env_file=None, **kwargs)


def test_provider_enforcement_requires_explicit_confirmed_budget():
    with pytest.raises(ValidationError):
        settings(api_provider_capacity_mode="enforce")


async def test_actual_create_and_parse_share_concurrency_and_release_on_disconnect(monkeypatch):
    entered = asyncio.Queue()
    release = asyncio.Event()
    opts = settings(api_provider_max_concurrent=1, api_provider_max_waiters=1, api_provider_wait_seconds=0.03)
    async def call(**kwargs):
        await entered.put(kwargs)
        await release.wait()
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="ok", parsed=Result(value="ok"), refusal=None))], model="fake", usage=None)
    monkeypatch.setattr(llm, "AsyncOpenAI", lambda **kwargs: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=call, parse=call))))
    clients = [llm.AsyncOpenAICompatibleLLMClient(api_key="fake", model="fake", capacity_settings=opts) for _ in range(2)]
    request = ChatCompletionRequest([ChatMessage("user", "hi")])
    first = asyncio.create_task(clients[0].complete(request))
    await asyncio.wait_for(entered.get(), 1)
    from app.services.common.capacity import CapacityExceeded
    with pytest.raises(CapacityExceeded):
        await clients[1].complete_structured(StructuredCompletionRequest(request.messages), Result)
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first
    release.set()
    assert (await clients[1].complete_structured(StructuredCompletionRequest(request.messages), Result)).value == "ok"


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
    construction = []
    def sdk(**kwargs):
        construction.append(kwargs)
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=call)))
    monkeypatch.setattr(llm, "AsyncOpenAI", sdk)
    adapter = llm.AsyncOpenAICompatibleLLMClient(api_key="fake", model="fake", capacity_settings=opts)
    request = ChatCompletionRequest([ChatMessage("user", "hi")])
    assert (await adapter.complete(request)).content == "ok"
    from app.services.common.capacity import CapacityExceeded
    with pytest.raises(CapacityExceeded):
        await adapter.complete(request)
    assert len(calls) == 1 and calls[0]["max_completion_tokens"] == 100
    assert construction[0]["max_retries"] == 0


async def test_input_over_token_budget_never_reaches_provider(monkeypatch):
    opts = settings(api_provider_capacity_mode="enforce", api_provider_rpm=60,
        api_provider_tpm=100, api_provider_output_token_reserve=100)
    calls = []
    async def call(**kwargs):
        calls.append(kwargs)
    monkeypatch.setattr(llm, "AsyncOpenAI", lambda **kwargs: SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=call))))
    adapter = llm.AsyncOpenAICompatibleLLMClient(api_key="fake", model="fake", capacity_settings=opts)
    from app.services.common.capacity import CapacityExceeded
    with pytest.raises(CapacityExceeded):
        await adapter.complete(ChatCompletionRequest([ChatMessage("user", "x" * 200)]))
    assert not calls
