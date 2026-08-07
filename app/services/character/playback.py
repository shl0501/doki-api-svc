"""통화 화면 재생 계획 — 한 턴에 어떤 클립을 어떤 순서로 재생할지 고른다.

ADR-0012가 정한 재생 역할(idle·speaking·reaction)을 character_clip 자산(ADR-0014)
위에서 구현한다. 한 턴은 다음 순서로 재생된다:

    reaction (말하기 전 반응) -> speaking (발화) -> followup (말하기 뒤 연출) -> idle (대기 루프)

무드(good/bad)만 판정하고, 그 무드에 맞는 클립 중에서 무작위로 고른다. 트리거 매칭은
쓰지 않는다. 무드 판정은 이미 turn planner가 뽑아 둔 값(situation_tags·emotion)을 쓰므로
클립을 고르려고 LLM을 다시 부르지 않는다.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_clip import ClipMood, ClipPlayType, ClipStage
from app.services.character import clip as clip_service
from app.services.character_chat.persona.tags import NEGATIVE_EMOTIONS

# 무드를 bad 로 보는 상황 태그. planner emotion 은 자유 문자열이라(예: "depressed")
# 닫힌 목록만으로는 놓치는 게 많아, 태그를 1차 신호로 쓴다.
NEGATIVE_TAGS: frozenset[str] = frozenset(
    {"user_distress", "comfort_needed", "conflict", "boundary_test"}
)

# NEGATIVE_EMOTIONS(planner 공용 목록)가 놓치는 흔한 표현을 보충한다.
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


@dataclass(frozen=True)
class PlaybackPlan:
    """한 턴의 재생 계획. 값이 없는 자리는 None 이고 클라이언트는 그 단계를 건너뛴다."""

    mood: str
    reaction: dict[str, Any] | None
    speaking: dict[str, Any] | None
    followup: dict[str, Any] | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "mood": self.mood,
            "reaction": self.reaction,
            "speaking": self.speaking,
            "followup": self.followup,
        }


def mood_for_turn(emotion: str | None, situation_tags: Sequence[str] = ()) -> str:
    """이번 턴의 클립 무드(good/bad)를 정한다.

    상황 태그가 1차 신호다. planner emotion 은 자유 문자열이라 목록에 없는 단어가
    자주 나오지만(예: "depressed"), 태그는 닫힌 Literal 이라 안정적이다.
    """

    if NEGATIVE_TAGS.intersection(situation_tags):
        return ClipMood.BAD
    word = (emotion or "").strip().lower()
    if word in NEGATIVE_EMOTIONS or word in EXTRA_NEGATIVE_EMOTIONS:
        return ClipMood.BAD
    return ClipMood.GOOD


def _pick(
    pool: Sequence[dict[str, Any]],
    *,
    mood: str,
    rng: random.Random,
) -> dict[str, Any] | None:
    """무드가 맞는 클립 중에서 무작위로 고른다.

    트리거 매칭은 쓰지 않는다. 상황 태그와 클립 트리거는 어휘가 서로 달라 매칭이
    어긋나기 쉬웠고, 같은 무드 안의 클립은 어느 것이 나와도 자연스럽다.
    """

    if not pool:
        return None
    same_mood = [c for c in pool if (c.get("mood") or ClipMood.DEFAULT) == mood]
    # 무드가 맞는 게 없으면 무드는 포기한다(빈 화면보다 낫다).
    return rng.choice(same_mood or list(pool))


async def plan_playback(
    db: AsyncSession,
    character_id: int,
    *,
    emotion: str | None,
    situation_tags: Sequence[str] = (),
    seed: int | None = None,
    stage: int = ClipStage.DEFAULT,
) -> PlaybackPlan:
    """이번 턴에 재생할 클립을 고른다. 클립이 없으면 전부 None 인 계획을 돌려준다.

    stage는 이 사용자가 이 캐릭터와 올라간 관계 단계다. 단계마다 의상·장소가 통째로 다르니
    한 턴의 reaction·speaking·followup은 같은 단계에서 골라야 클립이 넘어갈 때 옷이 안 바뀐다.
    ADR-0015의 member_character.stage가 붙으면 호출측이 그 값을 넘긴다.
    """

    clips = await clip_service.call_clips(db, character_id, stage=stage)
    mood = mood_for_turn(emotion, situation_tags)
    rng = random.Random(seed)

    return PlaybackPlan(
        mood=mood,
        reaction=_pick(clips.get(ClipPlayType.REACTION) or [], mood=mood, rng=rng),
        speaking=_pick(clips.get(ClipPlayType.SPEAKING) or [], mood=mood, rng=rng),
        followup=_pick(clips.get(ClipPlayType.FOLLOWUP) or [], mood=mood, rng=rng),
    )
