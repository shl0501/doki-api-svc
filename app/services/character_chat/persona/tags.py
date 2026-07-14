# Ported from character-chat-poc src/character_chat_poc/domain/persona/tags.py (2026-07-15) — 로직 무수정, 임포트 경로만 변경.
from collections.abc import Iterable
from typing import Literal, get_args

SituationTag = Literal[
    "general",
    "greeting",
    "farewell",
    "playful_banter",
    "comfort_needed",
    "user_distress",
    "conflict",
    "user_shares_news",
    "references_past",
    "deep_talk",
    "task_help",
    "boundary_test",
]

SITUATION_TAGS: tuple[SituationTag, ...] = get_args(SituationTag)

GENERAL_TAG: SituationTag = "general"

# planner emotion의 부정 계열 (닫힌 목록) — recall concern 룰(spec §4.4)이 소비.
NEGATIVE_EMOTIONS = frozenset(
    {"sad", "anxious", "angry", "stressed", "tired", "scared", "lonely", "frustrated"}
)


def coerce_tags(raw: Iterable[str]) -> tuple[SituationTag, ...]:
    """스키마를 통과했어도 모르는 태그는 버린다 — domain이 최종 게이트 (spec §3.1).

    빈 결과는 ("general",)로 폴백. 중복 제거, 입력 순서 유지.
    """
    seen: list[SituationTag] = []
    for tag in raw:
        if tag in SITUATION_TAGS and tag not in seen:
            seen.append(tag)  # type: ignore[arg-type]
    return tuple(seen) if seen else (GENERAL_TAG,)
