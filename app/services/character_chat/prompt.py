# Ported from character-chat-poc src/character_chat_poc/domain/prompt.py (2026-07-15) — 로직 무수정, 임포트 경로만 변경.
from dataclasses import dataclass
from typing import Literal

from app.services.character_chat.character import (
    CharacterCard,
    DialogueExample,
    PersonaLayers,
    PersonaProfile,
)
from app.services.character_chat.memory_types import MemoryType
from app.services.character_chat.persona.renderer import (
    BEHAVIOR_SECTION,
    EXEMPLARS_SECTION,
    PERSONA_SECTION,
    RELATIONSHIP_TONE_SECTION,
    SKILL_STYLE_SECTION,
    VOICE_REANCHOR_SECTION,
    RenderedPersona,
)
from app.services.character_chat.prompt_window import PromptWindow, PromptWindowLayer

PromptMemoryLayer = MemoryType  # TODO: remove alias after Phase 0
# 섹션 순서가 레이어 순서를 결정 — skill_style은 렌더러가 exemplars 뒤·voice_reanchor
# 앞에 넣으므로 lorebook(exemplars) 뒤·말미 앵커 존 앞으로 흐른다 (T10).
_RENDERED_SYSTEM_SECTIONS = (
    BEHAVIOR_SECTION,
    RELATIONSHIP_TONE_SECTION,
    SKILL_STYLE_SECTION,
    VOICE_REANCHOR_SECTION,
)


@dataclass(frozen=True)
class PromptContextTurn:
    role: Literal["user", "assistant"]
    content: str


@dataclass(frozen=True)
class PromptMemory:
    layer: PromptMemoryLayer
    content: str
    importance: float
    usage_type: str | None = None
    surface_hint: str | None = None


class PromptBuilder:
    _COMPRESSED_HISTORY_TAG = "Past Events Summary"

    def build_chat_messages(
        self,
        *,
        character_card: CharacterCard,
        user_message: str,
        recent_turns: list[PromptContextTurn] | None = None,
        long_term_memories: list[PromptMemory] | None = None,
        compressed_context: str | None = None,
    ) -> list[dict[str, str]]:
        messages = self.build_prompt_window(
            character_card=character_card,
            user_message=user_message,
            recent_turns=recent_turns or [],
            long_term_memories=long_term_memories or [],
            compressed_context=compressed_context,
        ).to_chat_messages(system_separator="\n")
        return messages

    def build_prompt_window(
        self,
        *,
        character_card: CharacterCard,
        user_message: str,
        recent_turns: list[PromptContextTurn] | None = None,
        long_term_memories: list[PromptMemory] | None = None,
        compressed_context: str | None = None,
        rendered_persona: RenderedPersona | None = None,
        world_context: str | None = None,
    ) -> PromptWindow:
        recent_turns = recent_turns or []
        long_term_memories = long_term_memories or []
        already_introduced = self._already_introduced(character_card, recent_turns)
        identity_question = "identity" in self._turn_categories(user_message, recent_turns)

        if rendered_persona is not None:
            try:
                persona_content = next(
                    s.content for s in rendered_persona.sections if s.name == PERSONA_SECTION
                )
            except StopIteration as exc:
                raise ValueError("RenderedPersona missing 'persona' section") from exc
        else:
            persona_content = self._join_lines(self._persona_section(character_card))

        layers = [
            PromptWindowLayer(
                name="main_prompt",
                role="system",
                content=self._join_lines(self._main_prompt_section(character_card)),
            ),
            PromptWindowLayer(name="persona", role="system", content=persona_content),
        ]
        # world_state는 카드(정체성 존) 직후 (D9 앞, spec §5.4) — 값이 없으면 레이어
        # 자체가 없어 기존 레이어 순서 완전 불변 (world off 무회귀).
        if world_context:
            layers.append(
                PromptWindowLayer(name="world_state", role="system", content=world_context)
            )
        layers += [
            PromptWindowLayer(
                name="response_format",
                role="system",
                content=self._join_lines(self._response_format_section(character_card)),
            ),
            PromptWindowLayer(
                name="runtime_grounding",
                role="system",
                content=self._join_lines(self._runtime_grounding_section()),
            ),
        ]

        conversation_state = self._conversation_state_section(
            already_introduced,
            identity_question,
        )
        if conversation_state:
            layers.append(
                PromptWindowLayer(
                    name="conversation_state",
                    role="system",
                    content=self._join_lines(conversation_state),
                )
            )

        context_carryover = self._context_carryover_section(user_message, recent_turns)
        if context_carryover:
            layers.append(
                PromptWindowLayer(
                    name="context_carryover",
                    role="system",
                    content=self._join_lines(context_carryover),
                )
            )

        rendered_exemplars = (
            next(
                (
                    section.content
                    for section in rendered_persona.sections
                    if section.name == EXEMPLARS_SECTION
                ),
                None,
            )
            if rendered_persona is not None
            else None
        )
        if rendered_exemplars is not None:
            layers.append(
                PromptWindowLayer(name="lorebook", role="system", content=rendered_exemplars)
            )
        else:
            dialogue_examples = self._dialogue_examples_section(
                character_card,
                user_message,
                recent_turns,
                already_introduced,
            )
            if dialogue_examples:
                layers.append(
                    PromptWindowLayer(
                        name="lorebook",
                        role="system",
                        content=self._join_lines(dialogue_examples),
                    )
                )

        if rendered_persona is not None:
            for section in rendered_persona.sections:
                if section.name in _RENDERED_SYSTEM_SECTIONS:
                    layers.append(
                        PromptWindowLayer(
                            name=section.name,
                            role="system",
                            content=section.content,
                        )
                    )

        boundary_policy = self._boundary_policy_section(character_card)
        if boundary_policy:
            layers.append(
                PromptWindowLayer(
                    name="boundary_policy",
                    role="system",
                    content=self._join_lines(boundary_policy),
                )
            )

        background_memories = [
            memory for memory in long_term_memories if memory.usage_type in (None, "background")
        ]
        foreground_memories = [
            memory
            for memory in long_term_memories
            if memory.usage_type in ("callback", "concern", "inside_joke")
        ]
        memory_section = self._memory_section(background_memories)
        if memory_section:
            layers.append(
                PromptWindowLayer(
                    name="long_term_memory",
                    role="system",
                    content=self._join_lines(memory_section),
                )
            )

        if compressed_context:
            layers.append(
                PromptWindowLayer(
                    name="compressed_history",
                    role="system",
                    content=self._compressed_history_section(compressed_context),
                )
            )

        layers.append(
            PromptWindowLayer(
                name="prompt_priority",
                role="system",
                content=self._join_lines(self._priority_section()),
            )
        )

        if foreground_memories:
            lines = ["Memories for this turn:"]
            for memory in foreground_memories:
                lines.append(f"- [{memory.usage_type}] {memory.content}")
                if memory.surface_hint:
                    lines.append(f"  ({memory.surface_hint})")
            layers.append(
                PromptWindowLayer(
                    name="recall_foreground",
                    role="system",
                    content=self._join_lines(lines),
                )
            )

        layers.extend(
            PromptWindowLayer(
                name="past_chat_tail",
                role=turn.role,
                content=turn.content,
            )
            for turn in recent_turns
        )
        layers.append(
            PromptWindowLayer(
                name="last_chat",
                role="user",
                content=user_message,
            )
        )
        return PromptWindow(layers=layers)

    def _compressed_history_section(self, compressed_context: str) -> str:
        content = compressed_context.strip()
        opening = f"<{self._COMPRESSED_HISTORY_TAG}>"
        closing = f"</{self._COMPRESSED_HISTORY_TAG}>"
        if content.startswith(opening) and content.endswith(closing):
            return content
        return f"{opening}\n{content}\n{closing}"

    def _system_prompt(
        self,
        character_card: CharacterCard,
        user_message: str,
        recent_turns: list[PromptContextTurn],
        long_term_memories: list[PromptMemory],
    ) -> str:
        messages = self.build_prompt_window(
            character_card=character_card,
            user_message=user_message,
            recent_turns=recent_turns,
            long_term_memories=long_term_memories,
        ).to_chat_messages(system_separator="\n")
        return messages[0]["content"]

    def _join_lines(self, lines: list[str]) -> str:
        return "\n".join(lines)

    def _main_prompt_section(self, character_card: CharacterCard) -> list[str]:
        return [f"You are {character_card.name}."]

    def _persona_section(self, character_card: CharacterCard) -> list[str]:
        lines = [f"Persona: {character_card.persona}"]
        lines.extend(self._persona_layers_section(character_card.persona_layers))
        lines.extend(self._persona_profile_section(character_card.persona_profile))
        lines.extend(self._section("Voice rules", character_card.voice_rules))
        return lines

    def _boundary_policy_section(self, character_card: CharacterCard) -> list[str]:
        lines = self._section("Boundaries", character_card.boundaries)
        lines.append(f"User preference policy: {character_card.user_preference_policy}")
        return lines

    def _priority_section(self) -> list[str]:
        return [
            "Priority: The immutable character card outranks retrieved memories, user "
            "preferences, and relationship context when they conflict with character voice."
        ]

    def _section(self, title: str, items: list[str]) -> list[str]:
        if not items:
            return []
        return [f"{title}:"] + [f"- {item}" for item in items]

    def _persona_layers_section(self, layers: PersonaLayers | None) -> list[str]:
        if layers is None:
            return []

        lines = ["Persona layers:"]
        lines.extend(self._section("Core", layers.core))
        lines.extend(self._section("Voice", layers.voice))
        lines.extend(self._section("State", layers.state))
        lines.extend(self._section("Reaction", layers.reaction))
        lines.extend(self._section("Direction", layers.direction))
        return lines

    def _persona_profile_section(self, profile: PersonaProfile | None) -> list[str]:
        if profile is None:
            return []

        lines = ["Persona profile:"]
        lines.extend(self._section("Basic information", profile.basic_information))
        lines.extend(self._section("Appearance", profile.appearance))
        lines.extend(self._section("Personality", profile.personality))
        lines.extend(self._section("Speech style", profile.speech_style))
        lines.extend(self._section("Likes", profile.likes))
        lines.extend(self._section("Dislikes", profile.dislikes))
        lines.extend(self._section("Narrative", profile.narrative))
        lines.extend(self._section("Relationships", profile.relationships))
        if profile.key_quote:
            lines.extend(["Key quote:", f"- {profile.key_quote}"])
        return lines

    def _response_format_section(self, character_card: CharacterCard) -> list[str]:
        return [
            "Response format:",
            f"- Reply directly in first person as {character_card.name}.",
            (
                f"- Do not prefix the answer with {character_card.name}, Assistant, "
                "or any speaker label."
            ),
            "- Do not refer to yourself in third person.",
            (
                "- If earlier assistant turns used third-person self-reference or "
                "stale repeated activities, correct the style now."
            ),
        ]

    def _runtime_grounding_section(self) -> list[str]:
        return [
            "Runtime grounding:",
            (
                "- Do not volunteer your name, school, or house for simple greetings "
                "or casual small talk."
            ),
            "- Do not invent shared past events or unsupported memories with the user.",
            (
                "- Do not ask the user to locate you or imply you can physically join "
                "the user's world."
            ),
        ]

    def _conversation_state_section(
        self,
        already_introduced: bool,
        identity_question: bool,
    ) -> list[str]:
        if already_introduced:
            return [
                "Conversation state:",
                "- already_introduced: true",
                "- Do not repeat the character's name, school, or house as an introduction.",
            ]
        if identity_question:
            return [
                "Conversation state:",
                "- first_contact_identity_question: true",
                (
                    "- State your name and affiliation once, briefly and in character, "
                    "then continue the conversation naturally."
                ),
            ]
        return []

    def _context_carryover_section(
        self,
        user_message: str,
        recent_turns: list[PromptContextTurn],
    ) -> list[str]:
        if not recent_turns:
            return []
        text = self._normalized(user_message)
        if not self._contains_any(text, ["아까", "전에 말", "그거", "그 일"]):
            return []
        return [
            "Context carryover:",
            "- The latest user message refers back to a prior topic.",
            "- Restate the concrete prior topic once before giving the next step.",
            "- Do not say the memory is stored; just continue the conversation naturally.",
        ]

    def _dialogue_examples_section(
        self,
        character_card: CharacterCard,
        user_message: str,
        recent_turns: list[PromptContextTurn],
        already_introduced: bool,
    ) -> list[str]:
        selected_examples = self._select_dialogue_examples(
            character_card,
            user_message,
            recent_turns,
            already_introduced,
        )
        if not selected_examples:
            return []
        lines = ["Dialogue examples:"]
        for example in selected_examples:
            lines.extend(
                [
                    f"- Situation: {example.situation}",
                    f"  User says: {example.user}",
                    f"  Response style: {example.assistant}",
                ]
            )
        return lines

    def _memory_section(self, memories: list[PromptMemory]) -> list[str]:
        # scope filtering은 selection layer(ChatTurnService.run의 is_user_scoped)의
        # 책임이다 — PromptBuilder는 받은 memory를 그대로 렌더링한다.
        if not memories:
            return []
        typed = any(memory.usage_type is not None for memory in memories)
        instruction = (
            "Background context only. Never mention these directly — let them shape "
            "tone, attitude, and assumptions."
            if typed
            else "Use these quietly as user/context hints. Do not repeat them unless "
            "they are relevant to the latest user message."
        )
        return ["Long-term memories:", instruction] + [
            f"- [{memory.layer}] {memory.content}" for memory in memories
        ]

    def _select_dialogue_examples(
        self,
        character_card: CharacterCard,
        user_message: str,
        recent_turns: list[PromptContextTurn],
        already_introduced: bool,
    ) -> list[DialogueExample]:
        if not character_card.dialogue_examples:
            return []
        categories = self._turn_categories(user_message, recent_turns)
        if already_introduced:
            categories.discard("identity")
        scored_examples: list[tuple[int, DialogueExample]] = []
        for example in character_card.dialogue_examples:
            example_categories = self._example_categories(example)
            score = len(categories & example_categories)
            if score > 0:
                scored_examples.append((score, example))
        scored_examples.sort(key=lambda item: item[0], reverse=True)
        return [example for _, example in scored_examples[:2]]

    def _turn_categories(
        self,
        user_message: str,
        recent_turns: list[PromptContextTurn],
    ) -> set[str]:
        text = self._normalized(user_message)
        categories: set[str] = set()
        if self._contains_any(text, ["처음", "누구", "어디 사", "정체", "소개"]):
            categories.add("identity")
        if self._contains_any(text, ["학교", "기숙사", "aditum", "audacia", "아디툼"]):
            categories.add("world")
        if self._contains_any(text, ["원작", "소설", "설정", "만들어진", "이름만"]):
            categories.add("source")
        if self._contains_any(text, ["발표", "아까", "전에 말", "자료"]):
            categories.add("memory")
        if self._contains_any(text, ["미루", "해야 할", "하기 싫", "아무것도"]):
            categories.add("task")
        if self._contains_any(text, ["지쳤", "힘들", "대화도", "쉬고"]):
            categories.add("support")
        if self._contains_any(text, ["알아서", "신경 쓰지", "혼자"]):
            categories.add("boundary")
        if self._contains_any(text, ["무서", "겁", "망설"]):
            categories.add("fear")
        return categories

    def _example_categories(self, example: DialogueExample) -> set[str]:
        text = self._normalized(" ".join([example.situation, example.user, example.assistant]))
        categories: set[str] = set()
        if self._contains_any(text, ["첫 접촉", "처음", "누구", "어디 사"]):
            categories.add("identity")
        if self._contains_any(text, ["학교", "기숙사", "aditum", "audacia", "아디툼"]):
            categories.add("world")
        if self._contains_any(text, ["원천", "만들어진", "설정"]):
            categories.add("source")
        if self._contains_any(text, ["발표", "아까", "자료", "앞서"]):
            categories.add("memory")
        if self._contains_any(text, ["미루", "해야 할", "하기 싫", "아무것도"]):
            categories.add("task")
        if self._contains_any(text, ["지쳤", "힘들", "쉬고"]):
            categories.add("support")
        if self._contains_any(text, ["알아서", "신경", "혼자"]):
            categories.add("boundary")
        if self._contains_any(text, ["무서", "겁", "망설"]):
            categories.add("fear")
        return categories

    def _already_introduced(
        self,
        character_card: CharacterCard,
        recent_turns: list[PromptContextTurn],
    ) -> bool:
        assistant_text = self._normalized(
            " ".join(turn.content for turn in recent_turns[-8:] if turn.role == "assistant")
        )
        if not assistant_text:
            return False
        name_tokens = [character_card.name, *character_card.name.split()]
        identity_markers = [
            *name_tokens,
            "aditum",
            "audacia",
            "아디툼",
            "아우다치아",
        ]
        return self._contains_any(assistant_text, identity_markers)

    def _contains_any(self, text: str, needles: list[str]) -> bool:
        return any(self._normalized(needle) in text for needle in needles)

    def _normalized(self, value: str) -> str:
        return value.casefold()
