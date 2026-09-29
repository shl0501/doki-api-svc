"""턴의 무드(good/bad) 판정.

채팅 사진(`photo_plan`)이 어떤 무드의 사진을 고를지 정할 때 쓴다.

예전에는 통화 화면의 재생 계획(reaction → speaking → followup → idle)도 여기서 세웠다.
입이 움직이는 세그먼트로 바뀌면서 서버는 계획을 세우지 않는다 — 말한 뒤의 몸짓만
앱이 `POST /characters/{id}/followup-clip` 으로 따로 청하고, 그 선택은 `clip_picker` 가 한다.
"""

from __future__ import annotations

from typing import Sequence

from app.models.character.character_clip import ClipMood

# 무드를 bad 로 보는 상황 태그. emotion 은 자유 문자열이라(예: "depressed")
# 닫힌 목록만으로는 놓치는 게 많아, 태그를 1차 신호로 쓴다.
NEGATIVE_TAGS: frozenset[str] = frozenset(
    {"user_distress", "comfort_needed", "conflict", "boundary_test"}
)

# 부정 계열 감정 단어(닫힌 목록).
NEGATIVE_EMOTIONS: frozenset[str] = frozenset(
    {"sad", "anxious", "angry", "stressed", "tired", "scared", "lonely", "frustrated"}
)

# 위 목록이 놓치는 흔한 표현을 보충한다.
EXTRA_NEGATIVE_EMOTIONS: frozenset[str] = frozenset(
    {
        "depressed",
        "hopeless",
        "overwhelmed",
        "upset",
        "disappointed",
        "worried",
        "hurt",
        "exhausted",
        "annoyed",
        "irritated",
        "guilty",
        "ashamed",
        "grief",
        "heartbroken",
        "insecure",
        "helpless",
    }
)


def mood_for_turn(emotion: str | None, situation_tags: Sequence[str] = ()) -> str:
    """이번 턴의 무드(good/bad)를 정한다.

    상황 태그가 1차 신호다. emotion 은 자유 문자열이라 목록에 없는 단어가 자주
    나오지만(예: "depressed"), 태그는 닫힌 목록이라 안정적이다. 신호가 없으면 good 이다.
    """

    if NEGATIVE_TAGS.intersection(situation_tags):
        return ClipMood.BAD
    word = (emotion or "").strip().lower()
    if word in NEGATIVE_EMOTIONS or word in EXTRA_NEGATIVE_EMOTIONS:
        return ClipMood.BAD
    return ClipMood.GOOD
