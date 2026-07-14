"""소형 LLM 1콜 턴 사전 계획 (poc application/turn_planner.py의 async 재작성, 2026-07-15).

프롬프트 문안·출력 스키마·DEFAULT_PLAN degrade 계약은 poc와 동일하게 유지.
skills fenced 경로(allowed_skills/diversity_nudge)는 미이식 — 항상 legacy 프롬프트.
실패 계약: LLM 실패·비활성·클라이언트 부재 → DEFAULT_PLAN 변형 + 로그.
예외는 절대 호출자에게 전파되지 않는다.
"""

import logging
import time

from pydantic import BaseModel, ConfigDict, Field

from app.services.character_chat.llm.types import ChatMessage, StructuredCompletionRequest
from app.services.character_chat.persona.tags import SITUATION_TAGS, SituationTag, coerce_tags
from app.services.character_chat.prompt import PromptContextTurn

logger = logging.getLogger(__name__)

_PLANNER_SYSTEM_PROMPT = (
    "You are a dialogue turn planner for a character-chat system. "
    "Read the recent conversation and the latest user message, then output JSON with: "
    "situation_tags (1-3 tags describing the current situation, ONLY from this list: "
    + ", ".join(SITUATION_TAGS)
    + "), emotion (one lowercase English word for the user's likely emotion), "
    "skill (one dialogue act such as answer, comfort, tease, deflect), "
    "recall_hints (0-3 short Korean keyword phrases naming past topics worth recalling; "
    "empty list if none)."
)

_RECENT_TAIL_FOR_PLANNER = 6


class PlannerRawOutput(BaseModel):
    """LLM 스키마 (자유 문자열 태그 — 최종 게이트는 coerce_tags)."""

    model_config = ConfigDict(extra="forbid")

    situation_tags: list[str] = Field(min_length=1, max_length=3)
    emotion: str
    skill: str
    recall_hints: list[str] = Field(default_factory=list, max_length=3)


class TurnPlan(BaseModel):
    model_config = ConfigDict(frozen=True)

    situation_tags: tuple[SituationTag, ...]
    emotion: str
    skill: str  # 기본 경로에선 로깅만 — skills 기능 이식 시 소비
    recall_hints: tuple[str, ...]
    degraded: bool = False
    degrade_reason: str | None = None
    elapsed_ms: float | None = None


DEFAULT_PLAN = TurnPlan(
    situation_tags=("general",),
    emotion="neutral",
    skill="answer",
    recall_hints=(),
    degraded=True,
)


class TurnPlanner:
    def __init__(self, *, client, enabled: bool = True) -> None:
        self._client = client
        self._enabled = enabled

    async def plan(
        self, *, user_message: str, recent_turns: list[PromptContextTurn]
    ) -> TurnPlan:
        if not self._enabled:
            return DEFAULT_PLAN.model_copy(update={"degrade_reason": "disabled"})
        if self._client is None:
            return DEFAULT_PLAN.model_copy(update={"degrade_reason": "no_client"})
        started = time.perf_counter()
        try:
            raw = await self._client.complete_structured(
                StructuredCompletionRequest(
                    messages=self._build_messages(user_message, recent_turns),
                    temperature=0.0,
                ),
                PlannerRawOutput,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000
            return TurnPlan(
                situation_tags=coerce_tags(raw.situation_tags),
                emotion=raw.emotion,
                skill=raw.skill,
                recall_hints=tuple(raw.recall_hints),
                degraded=False,
                elapsed_ms=elapsed_ms,
            )
        except Exception as exc:  # degrade 계약 — 어떤 예외도 전파하지 않는다
            logger.warning(
                "turn_plan.failed planner_client=%s error=%s: %s",
                type(self._client).__name__,
                type(exc).__name__,
                exc,
            )
            return DEFAULT_PLAN.model_copy(update={"degrade_reason": "llm_error"})

    def _build_messages(
        self, user_message: str, recent_turns: list[PromptContextTurn]
    ) -> list[ChatMessage]:
        tail = recent_turns[-_RECENT_TAIL_FOR_PLANNER:]
        transcript = "\n".join(f"{turn.role}: {turn.content}" for turn in tail)
        user_content = (
            f"Recent conversation:\n{transcript}\n\nLatest user message:\n{user_message}"
            if transcript
            else f"Latest user message:\n{user_message}"
        )
        return [
            ChatMessage(role="system", content=_PLANNER_SYSTEM_PROMPT),
            ChatMessage(role="user", content=user_content),
        ]
