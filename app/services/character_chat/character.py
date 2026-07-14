# Ported from character-chat-poc src/character_chat_poc/domain/character.py (2026-07-15) — 로직 무수정, 임포트 경로만 변경.
from dataclasses import dataclass, field


@dataclass(frozen=True)
class DialogueExample:
    situation: str
    user: str
    assistant: str


@dataclass(frozen=True)
class PersonaProfile:
    basic_information: list[str] = field(default_factory=list)
    appearance: list[str] = field(default_factory=list)
    personality: list[str] = field(default_factory=list)
    speech_style: list[str] = field(default_factory=list)
    likes: list[str] = field(default_factory=list)
    dislikes: list[str] = field(default_factory=list)
    narrative: list[str] = field(default_factory=list)
    relationships: list[str] = field(default_factory=list)
    key_quote: str | None = None


@dataclass(frozen=True)
class PersonaLayers:
    """DEPRECATED (Phase 1): absorbed into PersonaSpec.identity.facts via mapping.py;
    kept for legacy card JSON compat; new characters use
    data/characters/<id>.persona.json; removal planned with legacy-format retirement.
    """

    core: list[str] = field(default_factory=list)
    voice: list[str] = field(default_factory=list)
    state: list[str] = field(default_factory=list)
    reaction: list[str] = field(default_factory=list)
    direction: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class CharacterCard:
    name: str
    persona: str
    voice_rules: list[str]
    boundaries: list[str]
    user_preference_policy: str
    dialogue_examples: list[DialogueExample] = field(default_factory=list)
    persona_profile: PersonaProfile | None = None
    persona_layers: PersonaLayers | None = None
