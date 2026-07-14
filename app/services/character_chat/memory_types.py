# Ported from character-chat-poc src/character_chat_poc/domain/memory_types.py (2026-07-15) — 로직 무수정, 임포트 경로만 변경.
from typing import Literal, get_args

MemoryType = Literal["episodic", "semantic", "relational", "self", "prospective"]
MemorySubject = Literal["user", "character", "shared"]

MEMORY_TYPES: tuple[str, ...] = get_args(MemoryType)
MEMORY_SUBJECTS: tuple[str, ...] = get_args(MemorySubject)

_LEGACY_TO_V2: dict[str, MemoryType] = {
    "preference": "semantic",
    "relationship": "relational",
}


def to_memory_type(value: str) -> MemoryType | None:
    """v2 타입은 통과, 레거시 레이어는 매핑, 폐기 레이어(skill/honcho)·미지 값은 None."""
    if value in MEMORY_TYPES:
        return value  # type: ignore[return-value]
    return _LEGACY_TO_V2.get(value)


def to_memory_subject(value: str) -> MemorySubject | None:
    """canonical subject는 통과, 그 외 값은 None (None = prefix heuristic fallback 대상).

    대소문자·공백 정규화하지 않음 — 정규화는 extractor 경계 책임.
    """
    if value in MEMORY_SUBJECTS:
        return value  # type: ignore[return-value]
    return None
