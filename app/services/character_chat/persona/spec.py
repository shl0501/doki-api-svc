# Ported from character-chat-poc src/character_chat_poc/domain/persona/spec.py (2026-07-15) — 로직 무수정, 임포트 경로만 변경.
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.character_chat.persona.tags import SituationTag

RelationshipBand = Literal["early", "established", "intimate"]
DriftLevel = Literal["none", "mild", "severe"]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Identity(_Frozen):
    name: str
    background: str = ""
    facts: tuple[str, ...] = ()
    boundaries: tuple[str, ...] = ()
    user_preference_policy: str = ""


class Catchphrase(_Frozen):
    phrase: str
    note: str = ""  # 사용 맥락 설명 (빈도 목표는 drift baseline이 소비)


class SentenceLengthSpec(_Frozen):
    target_mean_chars: int
    max_chars: int


class VoiceSpec(_Frozen):
    speech_level: Literal["banmal", "jondaetmal", "mixed"] = "mixed"
    forbidden_words: tuple[str, ...] = ()
    catchphrases: tuple[Catchphrase, ...] = ()
    sentence_length: SentenceLengthSpec | None = None
    emoji_policy: Literal["none", "sparse", "free"] = "free"
    style_notes: tuple[str, ...] = ()  # 기계화 불가 규칙은 산문 보존


class BehaviorRule(_Frozen):
    trigger_tags: tuple[SituationTag, ...]
    response_style: str
    examples: tuple[str, ...] = ()


class ToneBound(_Frozen):
    style_directive: str
    avoid: tuple[str, ...] = ()


class Exemplar(_Frozen):
    tags: tuple[SituationTag, ...] = Field(min_length=1)
    situation: str = ""
    user_message: str
    character_reply: str
    # SkillId 문자열 — 순환 임포트 회피로 str (catalog→spec 방향 의존)
    skill: str | None = None


class MoodOption(_Frozen):
    value: str
    cause: str


class RoutineSlot(_Frozen):
    label: str
    moods: tuple[MoodOption, ...] = Field(min_length=1)


class ArcTemplate(_Frozen):
    name: str
    total_steps: int = Field(ge=1)
    steps: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _steps_length_matches_total(self) -> "ArcTemplate":
        if len(self.steps) != self.total_steps:
            raise ValueError(
                f"steps 길이({len(self.steps)})가 total_steps({self.total_steps})와 다름"
            )
        return self


WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class WorldConfig(_Frozen):
    # routine 키는 "mon".."sun" (WEEKDAY_KEYS — tick도 동일 규약을 import해 사용)
    routine: dict[str, tuple[RoutineSlot, ...]] = Field(default_factory=dict)
    arc_templates: tuple[ArcTemplate, ...] = ()

    @model_validator(mode="after")
    def _routine_keys_are_weekdays(self) -> "WorldConfig":
        unknown = set(self.routine) - set(WEEKDAY_KEYS)
        if unknown:
            raise ValueError(f"routine 키는 {WEEKDAY_KEYS}만 허용: {sorted(unknown)}")
        return self


class PersonaSpec(_Frozen):
    identity: Identity
    voice_spec: VoiceSpec = VoiceSpec()
    behavioral_policy: tuple[BehaviorRule, ...] = ()
    # dict은 frozen 모델 안에서도 가변 (비대칭 수용 — spec은 build-once/read-only)
    relationship_policy: dict[RelationshipBand, ToneBound] = Field(default_factory=dict)
    exemplar_bank: tuple[Exemplar, ...] = ()
    world: WorldConfig | None = None  # world 키 없던 기존 persona JSON도 로드 가능 (하위호환)
    # skill_id → style_directive (SkillId 대신 str — Exemplar.skill과 동일한 순환 임포트 회피)
    skill_styles: dict[str, str] = Field(default_factory=dict)
