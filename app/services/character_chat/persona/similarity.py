# Ported from character-chat-poc src/character_chat_poc/domain/persona/similarity.py (2026-07-15) — 로직 무수정, 임포트 경로만 변경.
"""문자 트라이그램 유사도 — exemplar 입력-일치 제외(P3b)와 eval 복창 감지가 공유.

표면 casefold 텍스트 기준 (공백 유지) — eval/persona_probes의 기존 계약과 동일.
"""


def char_trigram_similarity(a: str, b: str) -> float:
    grams_a = _char_trigrams(a)
    grams_b = _char_trigrams(b)
    if not grams_a or not grams_b:
        return 0.0
    return len(grams_a & grams_b) / len(grams_a | grams_b)


def _char_trigrams(text: str) -> set[str]:
    folded = text.casefold()
    return {folded[i : i + 3] for i in range(max(0, len(folded) - 2))}
