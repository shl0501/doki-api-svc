"""클립 선택 모델에 reasoning_effort 를 보낼지 — 생각하지 않는 OpenAI 모델에는 보내지 않는다.

dev 는 CLIP_PICK_LLM_PROVIDER=openai, CLIP_PICK_LLM_MODEL=gpt-4.1-nano 다. 기본값
reasoning_effort="none" 을 그대로 보내면 OpenAI 가 매 호출을 400 으로 거절해 감정 영상이
규칙 폴백으로만 골라졌다(2026-10-05).
"""

import pytest

from app.config import Settings
from app.services.character_chat.llm.client import build_clip_pick_llm_client


def _settings(provider: str, model: str) -> Settings:
    return Settings(
        clip_pick_llm_provider=provider,
        clip_pick_llm_model=model,
        openai_api_key="sk-test",
        gemini_api_key="g-test",
    )


@pytest.mark.parametrize("model", ["gpt-4.1-nano", "gpt-4.1-mini", "gpt-4o-mini"])
def test_non_reasoning_openai_models_get_no_reasoning_effort(model):
    client = build_clip_pick_llm_client(_settings("openai", model))
    assert client is not None
    assert client._reasoning_effort is None


@pytest.mark.parametrize("provider, model", [("openai", "gpt-5-mini"), ("openai", "o4-mini"), ("gemini", "gemini-3.5-flash")])
def test_reasoning_models_keep_the_setting(provider, model):
    client = build_clip_pick_llm_client(_settings(provider, model))
    assert client is not None
    assert client._reasoning_effort == "none"
