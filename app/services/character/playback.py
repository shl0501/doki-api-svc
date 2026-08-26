"""통화 화면 재생 계획 — 한 턴에 어떤 클립을 어떤 순서로 재생할지 고른다.

ADR-0012가 정한 재생 역할(idle·speaking·reaction)을 character_clip 자산(ADR-0014)
위에서 구현한다. 한 턴은 다음 순서로 재생된다:

    reaction (말하기 전 반응) -> speaking (발화) -> followup (말하기 뒤 연출) -> idle (대기 루프)

무드(good/bad)만 판정하고, 그 무드에 맞는 클립 중에서 무작위로 고른다. 트리거 매칭은
쓰지 않는다. 무드 판정은 이미 turn planner가 뽑아 둔 값(situation_tags·emotion)을 쓰므로
클립을 고르려고 LLM을 다시 부르지 않는다.
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from typing import Any, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_clip import ClipMood, ClipPlayType, ClipStage
from app.services.character import clip as clip_service
from app.services.character.clip_picker import pick_clip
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


def _mood_pool(
    pool: Sequence[dict[str, Any]], *, mood: str
) -> list[dict[str, Any]]:
    """무드가 맞는 후보만. 하나도 없으면 무드를 포기한다(빈 화면보다 낫다)."""
    same = [c for c in pool if (c.get("mood") or ClipMood.DEFAULT) == mood]
    return same or list(pool)


@dataclass(frozen=True)
class PlaybackContext:
    """DB 에서 읽어 둔 후보와 이번 턴의 무드.

    DB 조회를 선택과 분리해 둔 이유가 있다. reaction 은 유저 메시지만 있으면 정해지므로
    메인 LLM 과 병렬로 고르고 싶은데, AsyncSession 은 동시 사용이 안 된다. 그래서 DB 는
    여기서 한 번에 끝내고, 이후 선택 단계는 LLM 호출만 남겨 안전하게 병렬로 돌린다.
    """

    mood: str
    reaction_pool: list[dict[str, Any]]
    speaking_pool: list[dict[str, Any]]
    followup_pool: list[dict[str, Any]]
    rng: random.Random

    @property
    def speaking(self) -> dict[str, Any] | None:
        # 무드당 1편뿐이라 고를 것이 없다.
        return _pick(self.speaking_pool, mood=self.mood, rng=self.rng)


async def load_playback_context(
    db: AsyncSession,
    character_id: int,
    *,
    emotion: str | None,
    situation_tags: Sequence[str] = (),
    seed: int | None = None,
    stage: int = ClipStage.DEFAULT,
) -> PlaybackContext:
    """이번 턴의 후보를 DB 에서 읽는다. 여기까지가 DB 를 쓰는 유일한 구간이다."""
    clips = await clip_service.call_clips(db, character_id, stage=stage)
    mood = mood_for_turn(emotion, situation_tags)
    return PlaybackContext(
        mood=mood,
        reaction_pool=_mood_pool(clips.get(ClipPlayType.REACTION) or [], mood=mood),
        speaking_pool=list(clips.get(ClipPlayType.SPEAKING) or []),
        followup_pool=_mood_pool(clips.get(ClipPlayType.FOLLOWUP) or [], mood=mood),
        rng=random.Random(seed),
    )


async def pick_reaction(ctx: PlaybackContext, user_message: str) -> dict[str, Any] | None:
    """말하기 전 반응. 유저 메시지만 보므로 메인 LLM 을 기다리지 않아도 된다."""
    return await pick_clip(
        ctx.reaction_pool,
        role="reaction",
        context=f"유저: {user_message}" if user_message else "",
        rng=ctx.rng,
    )


async def pick_followup(
    ctx: PlaybackContext,
    reply_text: str,
    *,
    include_reactions: bool = False,
    user_message: str = "",
) -> dict[str, Any] | None:
    """말한 뒤 여운. 캐릭터가 방금 한 말에 어울려야 하므로 응답이 나온 뒤에 고른다.

    `include_reactions` 는 말하기 **전** 자리에 쓰던 클립까지 후보에 넣는다.
    끄덕임·박수·삐짐 같은 것들이라 말한 뒤에도 그대로 어울리는데, 슬롯 이름 때문에
    후보에서 빠져 있었다. 한 턴에 두 자리를 다 쓰는 경로(legacy plan)에서는 같은
    클립이 앞뒤로 두 번 나올 수 있으니 켜지 않는다.
    """
    pool = ctx.followup_pool
    if include_reactions:
        seen = {str(c.get("clip_key")) for c in pool}
        pool = list(pool) + [
            c for c in ctx.reaction_pool if str(c.get("clip_key")) not in seen
        ]
    # 캐릭터 대사만 보면 **무슨 일이 있었는지**를 모른다. 사용자가 농담을 던졌는데
    # 대사가 담담하면 웃는 클립이 안 나온다. 오간 말을 같이 보여 준다.
    lines = []
    if user_message:
        lines.append(f"유저가 한 말: {user_message}")
    if reply_text:
        lines.append(f"캐릭터가 방금 한 말: {reply_text}")
    return await pick_clip(
        pool,
        role="followup",
        context="\n".join(lines),
        rng=ctx.rng,
    )


async def plan_playback(
    db: AsyncSession,
    character_id: int,
    *,
    emotion: str | None,
    situation_tags: Sequence[str] = (),
    seed: int | None = None,
    stage: int = ClipStage.DEFAULT,
    user_message: str = "",
    reply_text: str = "",
) -> PlaybackPlan:
    """이번 턴에 재생할 클립을 고른다. 클립이 없으면 전부 None 인 계획을 돌려준다.

    무드로 후보를 좁힌 뒤 reaction·followup 은 LLM 이 내용에 맞춰 고른다. 두 자리는 보는
    맥락이 다르다 — reaction 은 방금 들어온 유저의 말에, followup 은 캐릭터가 방금 한 말에
    반응한다. speaking 은 무드당 1편뿐이라 고를 것이 없어 무드만 맞춘다.

    맥락이 비어 있거나 LLM 이 실패하면 무작위로 떨어진다(clip_picker 참고).

    stage는 이 사용자가 이 캐릭터와 올라간 관계 단계다. 단계마다 의상·장소가 통째로 다르니
    한 턴의 reaction·speaking·followup은 같은 단계에서 골라야 클립이 넘어갈 때 옷이 안 바뀐다.
    ADR-0015의 member_character.stage가 붙으면 호출측이 그 값을 넘긴다.
    """

    ctx = await load_playback_context(
        db,
        character_id,
        emotion=emotion,
        situation_tags=situation_tags,
        seed=seed,
        stage=stage,
    )
    reaction, followup = await asyncio.gather(
        pick_reaction(ctx, user_message),
        pick_followup(ctx, reply_text),
    )
    return PlaybackPlan(
        mood=ctx.mood, reaction=reaction, speaking=ctx.speaking, followup=followup
    )
