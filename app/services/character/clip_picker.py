"""통화 클립을 LLM 으로 고른다 — 말하기 전(reaction)·말한 뒤(followup) 두 자리.

무드(good/bad)만 보고 무작위로 뽑으면 "시험 붙었어!"에 고개를 젓는(head_shake) 일이
실제로 생긴다. 클립마다 한글 제목·설명과 트리거 태그가 이미 달려 있으니(character_clip,
character_clip_trigger) 그걸 후보 목록으로 주고 고르게 한다.

ADR-0012 가 트리거 매칭을 버린 이유는 "상황 태그와 클립 트리거의 어휘가 달라 문자열
매칭이 어긋난다"였다. 어휘가 달라도 의미로 고르는 건 LLM 이 잘하는 일이라, 같은 데이터를
다른 방식으로 다시 쓴다.

실패·타임아웃·후보 밖 응답은 전부 무작위로 떨어진다. 최악의 경우가 곧 기존 동작이므로
이 기능이 통화를 깨뜨릴 수 없다.
"""

from __future__ import annotations

import asyncio
import logging
import random
from typing import Any, Sequence

from functools import lru_cache

from app.config import get_settings
from app.services.character_chat.llm.client import build_clip_pick_llm_client
from app.services.character_chat.llm.types import ChatCompletionRequest, ChatMessage

logger = logging.getLogger(__name__)


@lru_cache
def _client():
    # 턴마다 두 번 부르므로 클라이언트를 매번 새로 만들지 않는다.
    # Settings 는 해시가 안 되므로 인자로 받지 않는다(무인자 캐시 — 기존 관례와 동일).
    return build_clip_pick_llm_client(get_settings())

_ROLE_GUIDE = {
    "reaction": "캐릭터가 대답하기 직전에 보일 반응이다. 방금 들어온 유저의 말에 반응한다.",
    "followup": "캐릭터가 말을 마친 뒤의 여운이다. 캐릭터 자신이 한 말에 어울려야 한다.",
}


# 후보 목록이 같으면 프롬프트도 같다. (캐릭터·단계·무드·역할) 조합이 최대 수십 개라
# 매 턴 문자열을 다시 조립할 이유가 없다. 후보 자체가 캐시되므로(clip.call_clips) 여기서는
# clip_key 순서만 키로 잡으면 충분하다.
_PROMPT_CACHE: dict[tuple[str, tuple[str, ...]], str] = {}


def _system_prompt(role: str, candidates: Sequence[dict[str, Any]]) -> str:
    cache_key = (role, tuple(str(c.get("clip_key")) for c in candidates))
    cached = _PROMPT_CACHE.get(cache_key)
    if cached is not None:
        return cached
    prompt = _build_system_prompt(role, candidates)
    _PROMPT_CACHE[cache_key] = prompt
    return prompt


def _build_system_prompt(role: str, candidates: Sequence[dict[str, Any]]) -> str:
    lines = [
        "너는 영상통화 캐릭터의 몸짓을 고르는 선택기다.",
        _ROLE_GUIDE.get(role, ""),
        "아래 후보 중 상황에 가장 어울리는 것 하나의 key만 출력한다.",
        "설명·문장·따옴표 없이 key 한 단어만 출력한다.",
        "",
        "후보:",
    ]
    for clip in candidates:
        triggers = ", ".join(clip.get("triggers") or [])
        parts = [
            str(clip.get("clip_key") or ""),
            str(clip.get("title") or ""),
            str(clip.get("description") or ""),
        ]
        line = " | ".join(p for p in parts if p)
        if triggers:
            line += f" | [{triggers}]"
        lines.append(f"- {line}")
    return "\n".join(line for line in lines if line is not None)


async def pick_clip(
    candidates: Sequence[dict[str, Any]],
    *,
    role: str,
    context: str,
    rng: random.Random,
) -> dict[str, Any] | None:
    """후보 중 하나. 후보가 비면 None, 그 외에는 항상 하나를 돌려준다."""
    if not candidates:
        return None
    fallback = rng.choice(list(candidates))
    if len(candidates) == 1 or not (context or "").strip():
        return fallback

    settings = get_settings()
    client = _client()
    if client is None:
        return fallback

    try:
        completion = await asyncio.wait_for(
            client.complete(
                ChatCompletionRequest(
                    messages=[
                        ChatMessage(role="system", content=_system_prompt(role, candidates)),
                        ChatMessage(role="user", content=context.strip()),
                    ],
                    temperature=0.0,
                )
            ),
            timeout=settings.clip_pick_timeout_seconds,
        )
    except Exception as exc:  # 타임아웃 포함 — 무엇이 나든 무작위로 떨어진다
        logger.warning("clip_pick.failed role=%s error=%s", role, type(exc).__name__)
        return fallback

    picked = (completion.content or "").strip().strip("\"'`").splitlines()[0].strip()
    by_key = {str(c.get("clip_key")): c for c in candidates}
    if picked in by_key:
        return by_key[picked]

    logger.info("clip_pick.invalid role=%s picked=%r", role, picked[:40])
    return fallback
