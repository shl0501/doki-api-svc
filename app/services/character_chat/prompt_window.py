# Ported from character-chat-poc src/character_chat_poc/domain/prompt_window.py (2026-07-15) — 로직 무수정, 임포트 경로만 변경.
from dataclasses import dataclass
from typing import Literal

PromptWindowRole = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class PromptWindowLayer:
    name: str
    role: PromptWindowRole
    content: str
    token_count: int | None = None


@dataclass(frozen=True)
class PromptWindow:
    layers: list[PromptWindowLayer]

    def to_chat_messages(self, *, system_separator: str = "\n\n") -> list[dict[str, str]]:
        messages: list[dict[str, str]] = []
        system_parts: list[str] = []

        def flush_system_parts() -> None:
            if system_parts:
                messages.append({"role": "system", "content": system_separator.join(system_parts)})
                system_parts.clear()

        for layer in self.layers:
            if not layer.content:
                continue
            if layer.role == "system":
                system_parts.append(layer.content)
                continue
            flush_system_parts()
            messages.append({"role": layer.role, "content": layer.content})

        flush_system_parts()
        return messages

    def debug_layers(self) -> list[dict[str, object]]:
        return [
            {
                "name": layer.name,
                "role": layer.role,
                "token_count": layer.token_count,
            }
            for layer in self.layers
            if layer.content
        ]

    def debug_layer_contents(self) -> list[dict[str, object]]:
        return [
            {
                "name": layer.name,
                "role": layer.role,
                "token_count": layer.token_count,
                "content": layer.content,
            }
            for layer in self.layers
            if layer.content
        ]
