"""통화 클립 선택을 jev(OpenCode `/systemone`)로 돌릴 때.

jev 는 글을 쓰지 않고 선택지마다 확률을 준다. 글 모델과 같은 지침·후보 설명을
선택지로 주고, 확률 순위를 같은 규칙(_apply_rules)에 넘기는지 본다.
"""

import random

import pytest

from app.config import Settings
from app.services.character import clip_picker
from app.services.character_chat.llm.client import (
    SystemOneChoiceClient,
    build_clip_pick_llm_client,
)

CANDIDATES = [
    {"clip_key": "joy_good", "title": "기뻐함", "mood": "good", "use_when": "좋은 소식"},
    {"clip_key": "pouty_bad", "title": "삐짐", "mood": "bad", "description": "입을 내민다",
     "use_when": "서운한 척"},
    {"clip_key": "rapport_good", "title": "맞장구", "mood": "good", "use_when": "가벼운 동의"},
]


def test_opencode_provider_builds_choice_client():
    client = build_clip_pick_llm_client(
        Settings(clip_pick_llm_provider="opencode", clip_pick_llm_model="jev-1.13",
                 opencode_api_key="oc-test")
    )
    assert isinstance(client, SystemOneChoiceClient)
    assert client.model == "jev-1.13"
    assert client._url == "https://opencode.ai/zen/v1/systemone"


def test_choice_client_keeps_idle_connection_between_turns():
    """통화 턴 사이(10~30초)에 TLS 를 다시 맺지 않게 쉬는 연결을 60초 쥔다."""
    client = build_clip_pick_llm_client(
        Settings(clip_pick_llm_provider="opencode", clip_pick_llm_model="jev-1.13",
                 opencode_api_key="oc-test")
    )
    assert client._http._transport._pool._keepalive_expiry == 60.0


def test_opencode_without_key_falls_back_to_none():
    assert build_clip_pick_llm_client(Settings(clip_pick_llm_provider="opencode")) is None


def test_choice_question_reuses_the_text_prompt():
    """지침과 후보 설명은 글 모델 프롬프트와 같은 문장이어야 한다 — 평가가 그 문장으로 쟀다."""
    instructions, criteria = clip_picker._choice_question(
        "followup", CANDIDATES, allow_none=True
    )
    prompt = clip_picker._build_system_prompt(
        "followup", CANDIDATES, allow_none=True, with_judgment=False
    )
    assert prompt.startswith(instructions)
    for key, text in criteria.items():
        if key != "none":
            assert f"- {key} | {text}" in prompt
    assert list(criteria)[-1] == "none"
    assert "1위" not in instructions


def test_choice_question_without_none():
    _, criteria = clip_picker._choice_question("followup", CANDIDATES, allow_none=False)
    assert "none" not in criteria


@pytest.mark.parametrize(
    "probs, expected",
    [
        ({"joy_good": 0.9, "rapport_good": 0.06, "pouty_bad": 0.04},
         ["joy_good", "rapport_good"]),
        ({"none": 0.6, "joy_good": 0.3}, ["none"]),
        ({"joy_good": 0.03, "pouty_bad": 0.02}, ["joy_good"]),
    ],
)
def test_rank_probabilities(probs, expected):
    ranked = clip_picker._rank_probabilities(probs, min_prob=0.05)
    assert [k for k, _ in ranked] == expected


class _FakeChoice(SystemOneChoiceClient):
    def __init__(self, probabilities):
        self.probabilities = probabilities
        self.calls = []

    async def choose(self, *, state, instructions, criteria):
        self.calls.append((state, instructions, criteria))
        return self.probabilities


@pytest.fixture
def fake_client(monkeypatch):
    def install(probabilities):
        fake = _FakeChoice(probabilities)
        monkeypatch.setattr(clip_picker, "_client", lambda: fake)
        return fake
    return install


CONTEXT = "유저: 오늘 시험 붙었어!\n캐릭터가 방금 한 말: 와 진짜요? 축하해요!"


async def test_pick_clip_uses_top_probability(fake_client):
    fake = fake_client({"joy_good": 0.8, "rapport_good": 0.15, "none": 0.05})
    chosen = await clip_picker.pick_clip(
        CANDIDATES, role="followup", context=CONTEXT, rng=random.Random(0), allow_none=True
    )
    assert chosen["clip_key"] == "joy_good"
    state, _, criteria = fake.calls[0]
    assert state == CONTEXT
    assert set(criteria) == {"joy_good", "pouty_bad", "rapport_good", "none"}


async def test_pick_clip_none_on_top(fake_client):
    fake_client({"none": 0.7, "rapport_good": 0.2})
    chosen = await clip_picker.pick_clip(
        CANDIDATES, role="followup", context=CONTEXT, rng=random.Random(0), allow_none=True
    )
    assert chosen is None


async def test_pick_clip_skips_recent_when_alternative_exists(fake_client):
    fake_client({"joy_good": 0.7, "rapport_good": 0.2})
    chosen = await clip_picker.pick_clip(
        CANDIDATES, role="followup", context=CONTEXT, rng=random.Random(0),
        allow_none=True, recent=["joy_good"],
    )
    assert chosen["clip_key"] == "rapport_good"


async def test_pick_clip_failure_uses_rule_fallback(fake_client, monkeypatch):
    fake = fake_client({})

    async def boom(**_):
        raise RuntimeError("down")

    monkeypatch.setattr(fake, "choose", boom)
    chosen = await clip_picker.pick_clip(
        CANDIDATES, role="followup", context=CONTEXT, rng=random.Random(0), allow_none=True
    )
    # "축하" → 기쁨 규칙
    assert chosen["clip_key"] == "joy_good"


async def test_pick_clip_records_trace_for_dev_debug(fake_client):
    clip_picker.last_trace.set(None)
    fake_client({"joy_good": 0.8, "rapport_good": 0.15})
    await clip_picker.pick_clip(
        CANDIDATES, role="followup", context=CONTEXT, rng=random.Random(0), allow_none=True
    )
    trace = clip_picker.last_trace.get()
    assert trace["protocol"] == "systemone"
    assert trace["picked"] == "joy_good"
    assert trace["ranked"][0] == ["joy_good", 0.8]
    assert isinstance(trace["elapsed_ms"], int)
