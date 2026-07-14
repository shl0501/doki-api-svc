# Ported from character-chat-poc src/character_chat_poc/domain/persona/voice_check.py (2026-07-15) — 로직 무수정, 임포트 경로만 변경.
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.services.character_chat.persona.spec import VoiceSpec

_EMOJI_PATTERN = re.compile("[\U0001f300-\U0001faff\U00002600-\U000027bf\U0001f000-\U0001f0ff❤️]")
# 존댓말 종결 감지 (결정적 근사 — 완벽 형태소 분석 아님):
# - "니다"가 습니다/-ㅂ니다(갑니다)를 모두 커버 (Phase 1 이월: -ㅂ니다 미탐 수정)
# - bare "니까"는 반말 연결어미("했으니까")와 충돌해 제거 (Phase 1 이월: 오탐 수정).
#   "합니까"류 -ㅂ니까는 미탐을 허용하는 트레이드오프 (십니까/습니까는 계속 잡힘).
_JONDAETMAL_ENDING = re.compile(r"(요|니다|세요|습니까|십니까)\s*[.!?…~]*\s*$")


class VoiceViolation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["forbidden_word", "emoji_policy", "speech_level"]
    detail: str


def check_voice(spec: VoiceSpec, text: str) -> tuple[VoiceViolation, ...]:
    """VoiceSpec 기반 결정적 위반 검사 (spec §7 — Phase 6 Verifier 선행 자산)."""
    violations: list[VoiceViolation] = []
    for word in spec.forbidden_words:
        if word in text:
            violations.append(VoiceViolation(kind="forbidden_word", detail=word))
    # VS16(U+FE0F)이 문자 클래스에 별도 멤버로 들어 있어 ❤️ 하나가 2회 매치된다 —
    # 카운트 전에 제거해 이모지 1개=1카운트를 보장한다 (sparse 오탐 방지).
    emoji_count = len(_EMOJI_PATTERN.findall(text.replace("️", "")))
    if spec.emoji_policy == "none" and emoji_count:
        violations.append(VoiceViolation(kind="emoji_policy", detail="emoji under none policy"))
    if spec.emoji_policy == "sparse" and emoji_count > 1:
        violations.append(
            VoiceViolation(kind="emoji_policy", detail=f"{emoji_count} emojis under sparse policy")
        )
    if spec.speech_level == "banmal":
        sentences = [s.strip() for s in re.split(r"(?<=[.!?…~])\s+", text) if s.strip()]
        for sentence in sentences:
            if _JONDAETMAL_ENDING.search(sentence):
                violations.append(VoiceViolation(kind="speech_level", detail=sentence))
    return tuple(violations)
