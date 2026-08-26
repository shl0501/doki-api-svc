"""클립 선택기를 바꿔 볼 때 쓰는 공용 조각.

목표는 하나다 — **상위 모델이 고른 것을 1초 안에 재현하는 것**. 그래서 여기서
재는 것도 둘뿐이다: 정답과 얼마나 같은가(일치율), 얼마나 걸리는가(지연).
"""

from __future__ import annotations

import json
import os
import pathlib
import statistics as st
import time
from dataclasses import dataclass

from openai import OpenAI

ROOT = pathlib.Path(__file__).parent

for line in (ROOT / ".env").read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"
OPENAI_BASE = "https://api.openai.com/v1"


def client_for(provider: str) -> OpenAI:
    if provider == "gemini":
        return OpenAI(api_key=os.environ["GEMINI_API_KEY"], base_url=GEMINI_BASE)
    return OpenAI(api_key=os.environ["OPENAI_API_KEY"], base_url=OPENAI_BASE)


@dataclass
class Variant:
    """한 번에 하나만 바꿔야 무엇이 효과였는지 알 수 있다."""

    name: str
    provider: str
    model: str
    effort: str | None = None
    # 프롬프트를 손보는 함수. None 이면 운영 프롬프트 그대로.
    rewrite: object = None
    # 모델에게 보여 줄 맥락을 줄이는 함수. None 이면 운영과 같이 최근 10줄 전부.
    # 채점은 언제나 **전체 맥락**으로 한다 — 덜 보고 고른 것이 전체를 아는 눈에
    # 어떻게 보이는지가 알고 싶은 것이므로.
    context_rewrite: object = None


def load_dataset() -> list[dict]:
    return json.loads((ROOT / "dataset.json").read_text())


def parse_pick(raw: str, keys: list[str]) -> str | None:
    """`1위: <key> <점수>` 에서 키만 뽑는다. none 은 '말하기로 떨어짐'을 뜻한다."""
    for line in (raw or "").splitlines():
        line = line.strip().strip("\"'`*")
        if not line.startswith("1위"):
            continue
        rest = line.split(":", 1)[-1].strip()
        token = rest.split()[0] if rest.split() else ""
        token = token.strip(",.")
        if token == "none":
            return "none"
        return token if token in keys else None
    return None


def ask(client: OpenAI, model: str, system: str, user: str, effort: str | None):
    kwargs: dict = {}
    if effort:
        kwargs["reasoning_effort"] = effort
    # gpt-5 계열은 temperature 를 안 받는다(기본값 고정).
    if not model.startswith("gpt-5"):
        kwargs["temperature"] = 0
    started = time.perf_counter()
    res = client.chat.completions.create(
        model=model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        **kwargs,
    )
    elapsed = time.perf_counter() - started
    return (res.choices[0].message.content or "").strip(), elapsed, res.usage


def summarize(times: list[float]) -> dict:
    if not times:
        return {}
    s = sorted(times)
    return {
        "p50": st.median(s),
        "p90": s[min(len(s) - 1, int(len(s) * 0.9))],
        "max": s[-1],
        "under_1s": sum(1 for t in s if t < 1.0) / len(s),
    }
