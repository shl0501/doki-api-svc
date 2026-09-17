import random
from types import SimpleNamespace

import pytest

from app.services.character import clip_picker
from app.services.character_chat.llm.client import OpenAICompatibleLLMError


class _BrokenClient:
    async def complete(self, _request):
        raise OpenAICompatibleLLMError("provider request failed")


def _settings():
    return SimpleNamespace(clip_pick_judgment=False, clip_pick_timeout_seconds=0.1)


@pytest.mark.asyncio
async def test_provider_failure_recovers_clear_anger_with_existing_candidate(monkeypatch):
    monkeypatch.setattr(clip_picker, "_client", lambda: _BrokenClient())
    monkeypatch.setattr(clip_picker, "get_settings", _settings)
    candidates = [
        {"clip_key": "sad_good", "url": "sad.mp4"},
        {"clip_key": "angry_good", "url": "angry.mp4"},
    ]

    picked = await clip_picker.pick_clip(
        candidates,
        role="followup",
        context=(
            "유저: 지랄하지마. 닥쳐 시발년아\n"
            "캐릭터가 방금 한 말: 방금 하신 말씀은 좀 거슬리네요."
        ),
        rng=random.Random(1),
        allow_none=True,
    )

    assert picked is not None
    assert picked["clip_key"] == "angry_good"


@pytest.mark.asyncio
async def test_provider_failure_keeps_neutral_line_still(monkeypatch):
    monkeypatch.setattr(clip_picker, "_client", lambda: _BrokenClient())
    monkeypatch.setattr(clip_picker, "get_settings", _settings)
    candidates = [
        {"clip_key": "smile_good", "url": "smile.mp4"},
        {"clip_key": "sad_good", "url": "sad.mp4"},
    ]

    picked = await clip_picker.pick_clip(
        candidates,
        role="followup",
        context="유저: 오늘 뭐 했어요?\n캐릭터가 방금 한 말: 그냥 집에 있었어요.",
        rng=random.Random(1),
        allow_none=True,
    )

    assert picked is None
