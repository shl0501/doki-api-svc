# Ported from character-chat-poc src/character_chat_poc/domain/persona/renderer.py (2026-07-15) — 로직 무수정, 임포트 경로만 변경.
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.services.character_chat.persona.similarity import char_trigram_similarity
from app.services.character_chat.persona.spec import DriftLevel, PersonaSpec, RelationshipBand
from app.services.character_chat.persona.tags import GENERAL_TAG, SituationTag

SectionName = Literal[
    "persona", "behavior", "relationship_tone", "exemplars", "skill_style", "voice_reanchor"
]

PERSONA_SECTION: SectionName = "persona"
BEHAVIOR_SECTION: SectionName = "behavior"
RELATIONSHIP_TONE_SECTION: SectionName = "relationship_tone"
EXEMPLARS_SECTION: SectionName = "exemplars"
SKILL_STYLE_SECTION: SectionName = "skill_style"
VOICE_REANCHOR_SECTION: SectionName = "voice_reanchor"
_EXEMPLAR_LIMIT = 2
# T8 게이트 계측 근거: 유저 입력이 exemplar user_message와 사실상 동일할 때 모델이
# 정답을 복창 — 베낄 원본을 렌더링에서 제외.
_EXEMPLAR_INPUT_ECHO_THRESHOLD = 0.6


class RenderedSection(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: SectionName
    content: str


class RenderedPersona(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    sections: tuple[RenderedSection, ...]
    selected_rule_indexes: tuple[int, ...] = ()
    selected_exemplar_indexes: tuple[int, ...] = ()
    reanchored: bool = False


def render(
    *,
    spec: PersonaSpec,
    situation_tags: tuple[SituationTag, ...],
    relationship_band: RelationshipBand,
    drift_level: DriftLevel,
    exemplar_rotation: int = 0,
    user_message: str | None = None,
    skill: str | None = None,
) -> RenderedPersona:
    """순수 함수 — LLM/IO 없음 (spec §4.3). Stage 1은 persona 기본면만.

    Stage 3에서 behavioral_policy/exemplar 태그 선택, Stage 2에서 re-anchoring이
    이 함수에 추가된다. situation_tags/relationship_band/drift_level 인자는
    그 확장의 고정 시그니처다.
    """
    sections = [RenderedSection(name=PERSONA_SECTION, content=_persona_section(spec))]
    situation_tag_set = set(situation_tags)

    selected_rule_indexes: list[int] = []
    behavior_lines: list[str] = []
    for index, rule in enumerate(spec.behavioral_policy):
        if situation_tag_set & set(rule.trigger_tags):
            selected_rule_indexes.append(index)
            behavior_lines.append(f"- {rule.response_style}")
            behavior_lines.extend(f"  Example: {example}" for example in rule.examples)
    if behavior_lines:
        sections.append(
            RenderedSection(
                name=BEHAVIOR_SECTION,
                content="Situation guidance:\n" + "\n".join(behavior_lines),
            )
        )

    tone = spec.relationship_policy.get(relationship_band)
    if tone is not None:
        lines = [f"Relationship tone: {tone.style_directive}"]
        if tone.avoid:
            lines.append("Avoid: " + ", ".join(tone.avoid))
        sections.append(RenderedSection(name=RELATIONSHIP_TONE_SECTION, content="\n".join(lines)))

    selected_exemplar_indexes = _select_exemplars(
        spec, situation_tags, exemplar_rotation, user_message, skill=skill
    )
    if selected_exemplar_indexes:
        lines = [
            "Dialogue examples (tone reference only — never reuse these sentences "
            "verbatim or near-verbatim):"
        ]
        for index in selected_exemplar_indexes:
            exemplar = spec.exemplar_bank[index]
            if exemplar.situation:
                lines.append(f"- Situation: {exemplar.situation}")
            lines.append(f"  User says: {exemplar.user_message}")
            lines.append(f"  Tone example: {exemplar.character_reply}")
        sections.append(RenderedSection(name=EXEMPLARS_SECTION, content="\n".join(lines)))

    # skill이 skill_styles에 없거나 skill=None → 섹션 생략, 무해 degrade (spec §4.5)
    # 빈 문자열 directive도 생략 — "This turn's action: " 빈 렌더 방지.
    directive = spec.skill_styles.get(skill) if skill is not None else None
    if directive:
        sections.append(
            RenderedSection(
                name=SKILL_STYLE_SECTION,
                content=f"This turn's action: {directive}",
            )
        )

    reanchored = False
    if drift_level == "severe":
        reanchor_section = _voice_reanchor_section(spec)
        if reanchor_section is not None:
            sections.append(reanchor_section)
            reanchored = True
    return RenderedPersona(
        sections=tuple(sections),
        selected_rule_indexes=tuple(selected_rule_indexes),
        selected_exemplar_indexes=selected_exemplar_indexes,
        reanchored=reanchored,
    )


def _persona_section(spec: PersonaSpec) -> str:
    lines = [f"Persona: {spec.identity.background}"]
    lines.extend(spec.identity.facts)
    if spec.voice_spec.style_notes:
        lines.append("Voice rules:")
        lines.extend(f"- {note}" for note in spec.voice_spec.style_notes)
    return "\n".join(lines)


def _select_exemplars(
    spec: PersonaSpec,
    situation_tags: tuple[SituationTag, ...],
    rotation: int = 0,
    user_message: str | None = None,
    skill: str | None = None,
) -> tuple[int, ...]:
    """태그 매치 풀에서 회전 선택 (P3 — 고정 top-2가 복창을 강화하던 문제).

    T5 라이브 계측 근거: 첫인사 응답이 exemplar와 완전 동일(echo=1.0).
    skill이 주어지면 에코 제외를 통과한 skill 매치 exemplar를 슬롯 0에 예약 (T10).
    """
    situation_tag_set = set(situation_tags)
    scored: list[tuple[int, int]] = []
    for index, exemplar in enumerate(spec.exemplar_bank):
        if _input_matches_exemplar(user_message, exemplar.user_message):
            continue
        score = len(set(exemplar.tags) & situation_tag_set)
        if score > 0:
            scored.append((score, index))
    if not scored:
        scored = [
            (1, index)
            for index, exemplar in enumerate(spec.exemplar_bank)
            if GENERAL_TAG in exemplar.tags
            and not _input_matches_exemplar(user_message, exemplar.user_message)
        ]
    scored.sort(key=lambda item: (-item[0], item[1]))
    pool = [index for _, index in scored]
    if len(pool) <= _EXEMPLAR_LIMIT:
        base = tuple(pool)
    else:
        offset = rotation % len(pool)
        rotated = pool[offset:] + pool[:offset]
        base = tuple(rotated[:_EXEMPLAR_LIMIT])
    if skill is None:
        return base
    skill_index = _skill_exemplar_index(spec, skill, user_message)
    if skill_index is None:
        return base
    # slot 0 고정(회전 없음)은 스킬당 exemplar 1개 전제 — 다중화 시 회전 재검토 (P3 전례).
    rest = [index for index in base if index != skill_index]
    return (skill_index, *rest[: _EXEMPLAR_LIMIT - 1])


def _skill_exemplar_index(spec: PersonaSpec, skill: str, user_message: str | None) -> int | None:
    """bank 순서 첫 skill 매치 — 태그 매치 pool로 한정하지 않는다 (T10 해석 고정).

    에코 제외(0.6 trigram)가 우선 — 제외를 통과한 후보 중에서만 skill 매치를 찾는다.
    """
    return next(
        (
            index
            for index, exemplar in enumerate(spec.exemplar_bank)
            if exemplar.skill == skill
            and not _input_matches_exemplar(user_message, exemplar.user_message)
        ),
        None,
    )


def _input_matches_exemplar(user_message: str | None, exemplar_user_message: str) -> bool:
    return (
        user_message is not None
        and char_trigram_similarity(user_message, exemplar_user_message)
        >= _EXEMPLAR_INPUT_ECHO_THRESHOLD
    )


def _voice_reanchor_section(spec: PersonaSpec) -> RenderedSection | None:
    inject_lines = [f"- {note}" for note in spec.voice_spec.style_notes]
    general_exemplars = [
        exemplar for exemplar in spec.exemplar_bank if GENERAL_TAG in exemplar.tags
    ][:2]
    inject_lines.extend(
        f"- Example reply: {exemplar.character_reply}" for exemplar in general_exemplars
    )
    if not inject_lines:
        return None
    lines = ["Voice re-anchoring: recent replies drifted from the character voice."]
    lines.extend(inject_lines)
    return RenderedSection(name=VOICE_REANCHOR_SECTION, content="\n".join(lines))
