# Ported from character-chat-poc src/character_chat_poc/adapters/character/json_file.py (2026-07-15) — 로직 무수정, 임포트 경로만 변경.
import json
from pathlib import Path
from typing import Any

from app.services.character_chat.character import (
    CharacterCard,
    DialogueExample,
    PersonaLayers,
    PersonaProfile,
)


class JSONCharacterCardProvider:
    def __init__(self, path: Path | str) -> None:
        self._path = Path(path)

    def load(self) -> CharacterCard:
        payload = json.loads(self._path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Character card must be a JSON object.")

        return CharacterCard(
            name=self._required_str(payload, "name"),
            persona=self._required_str(payload, "persona"),
            voice_rules=self._required_list(payload, "voice_rules"),
            boundaries=self._required_list(payload, "boundaries"),
            user_preference_policy=self._required_str(payload, "user_preference_policy"),
            dialogue_examples=self._optional_dialogue_examples(payload),
            persona_profile=self._optional_persona_profile(payload),
            persona_layers=self._optional_persona_layers(payload),
        )

    def _required_str(self, payload: dict[str, Any], field: str) -> str:
        value = payload.get(field)
        if not isinstance(value, str) or not value:
            raise ValueError(f"Character card is missing required field: {field}")
        return value

    def _required_list(self, payload: dict[str, Any], field: str) -> list[str]:
        value = payload.get(field)
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError(f"Character card is missing required field: {field}")
        return value

    def _optional_dialogue_examples(
        self,
        payload: dict[str, Any],
    ) -> list[DialogueExample]:
        value = payload.get("dialogue_examples", [])
        if not isinstance(value, list):
            raise ValueError("Character card field must be a list: dialogue_examples")

        examples: list[DialogueExample] = []
        for item in value:
            if not isinstance(item, dict):
                raise ValueError("Character card dialogue example must be an object.")
            examples.append(
                DialogueExample(
                    situation=self._required_str(item, "situation"),
                    user=self._required_str(item, "user"),
                    assistant=self._required_str(item, "assistant"),
                )
            )
        return examples

    def _optional_persona_profile(
        self,
        payload: dict[str, Any],
    ) -> PersonaProfile | None:
        value = payload.get("persona_profile")
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("Character card field must be an object: persona_profile")

        return PersonaProfile(
            basic_information=self._optional_profile_list(value, "basic_information"),
            appearance=self._optional_profile_list(value, "appearance"),
            personality=self._optional_profile_list(value, "personality"),
            speech_style=self._optional_profile_list(value, "speech_style"),
            likes=self._optional_profile_list(value, "likes"),
            dislikes=self._optional_profile_list(value, "dislikes"),
            narrative=self._optional_profile_list(value, "narrative"),
            relationships=self._optional_profile_list(value, "relationships"),
            key_quote=self._optional_profile_str(value, "key_quote"),
        )

    def _optional_persona_layers(
        self,
        payload: dict[str, Any],
    ) -> PersonaLayers | None:
        value = payload.get("persona_layers")
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("Character card field must be an object: persona_layers")

        return PersonaLayers(
            core=self._optional_layer_list(value, "core"),
            voice=self._optional_layer_list(value, "voice"),
            state=self._optional_layer_list(value, "state"),
            reaction=self._optional_layer_list(value, "reaction"),
            direction=self._optional_layer_list(value, "direction"),
        )

    def _optional_layer_list(
        self,
        payload: dict[str, Any],
        field: str,
    ) -> list[str]:
        value = payload.get(field, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError(f"Character card field must be a list: persona_layers.{field}")
        return value

    def _optional_profile_list(
        self,
        payload: dict[str, Any],
        field: str,
    ) -> list[str]:
        value = payload.get(field, [])
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError(f"Character card field must be a list: persona_profile.{field}")
        return value

    def _optional_profile_str(
        self,
        payload: dict[str, Any],
        field: str,
    ) -> str | None:
        value = payload.get(field)
        if value is None:
            return None
        if not isinstance(value, str) or not value:
            raise ValueError(f"Character card field must be a string: persona_profile.{field}")
        return value
