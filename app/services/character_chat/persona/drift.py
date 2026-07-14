# Ported from character-chat-poc src/character_chat_poc/domain/persona/drift.py (2026-07-15) — 로직 무수정, 임포트 경로만 변경.
from app.services.character_chat.persona.spec import DriftLevel, VoiceSpec
from app.services.character_chat.persona.voice_check import check_voice

_MILD_THRESHOLD = 0.15
_SEVERE_THRESHOLD = 0.6


def compute_drift(
    recent_character_utterances: tuple[str, ...],
    voice_spec: VoiceSpec,
) -> DriftLevel:
    """결정적 drift 산출 (spec §3.2, 병목 9). LLM 불필요.

    점수 = 위반 발화 비율 (발화별 위반 1개 이상이면 위반 발화).
    catchphrase 소멸 신호: 최근 발화 전체에 catchphrase가 0회면 +0.15.
    주의: voice_check의 존댓말 정규식은 -ㅂ니다 축약형(갑니다)을 놓치고(미탐)
    문장 끝 '니까' 연결어를 오탐하므로 비율은 근사치다 — 경계값은 보수적으로 유지.
    """
    if not recent_character_utterances:
        return "none"
    violating = sum(
        1 for utterance in recent_character_utterances if check_voice(voice_spec, utterance)
    )
    score = violating / len(recent_character_utterances)
    if voice_spec.catchphrases:
        joined = " ".join(recent_character_utterances)
        if not any(c.phrase in joined for c in voice_spec.catchphrases):
            score += 0.15
    if score >= _SEVERE_THRESHOLD:
        return "severe"
    if score >= _MILD_THRESHOLD:
        return "mild"
    return "none"
