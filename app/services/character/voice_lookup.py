"""통화 언어 결정과 Voice 선택 — 규칙 하나(ADR-0025).

통합 계정 선택에서 도출한 콘텐츠 코드가 통화 언어를 정하고, 캐릭터 음성 묶음
(`character.voice_id` → `character_voice_language`)에서 그 언어의 voice-svc Voice UUID 를
고른다. 없으면 `VoiceLanguageUnavailable`(409)이다 — 다른 언어 Voice 로 대신 읽거나
자막만으로 여는 특례는 없다. 같은 언어가 chat-svc 세션 몸통의 `locale` 로 실리므로
콘텐츠 언어와 음성 언어는 한 결정에서 나온다.
"""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import HTTPException, status
from sqlalchemy import select

from app.models.character.character import Character
from app.models.character.character_voice import CharacterVoiceLanguage
from app.services.member.preferences import read_account_locale

ERROR_CODE = "VOICE_LANGUAGE_NOT_AVAILABLE"


class VoiceLanguageUnavailable(Exception):
    """캐릭터 음성 묶음에 요청 언어의 Voice 가 없다. 통화는 열리지 않는다(409)."""

    def __init__(self, *, character_id: int, locale: str, available: list[str]):
        super().__init__(f"character={character_id} locale={locale} available={available}")
        self.character_id = character_id
        self.locale = locale
        self.available = available

    def detail(self) -> dict[str, object]:
        return {
            "code": ERROR_CODE,
            "retryable": False,
            "locale": self.locale,
            "available": list(self.available),
        }

    def http_error(self) -> HTTPException:
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=self.detail())


@dataclass(frozen=True, slots=True)
class CallVoice:
    """세션 몸통에 실을 값. `voice_id` 는 voice-svc Voice UUID 문자열이다."""

    locale: str
    voice_id: str

    def session_fields(self) -> dict[str, object]:
        return {"voiceId": self.voice_id, "locale": self.locale}


async def _voices(db, *, character_id: int) -> dict[str, object]:
    """캐릭터 묶음의 언어 → Voice UUID. 묶음이 NULL 이면 빈 사전."""
    rows = (
        await db.execute(
            select(CharacterVoiceLanguage.language, CharacterVoiceLanguage.voice_id)
            .join(Character, Character.voice_id == CharacterVoiceLanguage.character_voice_id)
            .where(Character.id == character_id)
            .order_by(CharacterVoiceLanguage.language)
        )
    ).all()
    return {row.language: row.voice_id for row in rows}


async def voice_languages(db, *, character_id: int) -> list[str]:
    """캐릭터 묶음에 Voice 가 있는 언어들(정렬)."""
    return sorted(await _voices(db, character_id=character_id))


async def pick_voice(db, *, character_id: int, language: str) -> str:
    """캐릭터 묶음에서 그 언어의 Voice UUID 하나. 없으면 `VoiceLanguageUnavailable`.

    묶음이 NULL 인 캐릭터도 같은 예외다(`available` 이 빈 목록).
    """
    available = await _voices(db, character_id=character_id)
    if language not in available:
        raise VoiceLanguageUnavailable(
            character_id=character_id, locale=language, available=sorted(available)
        )
    return str(available[language])


async def resolve_call_voice(db, *, member_id: int, character_id: int) -> CallVoice:
    """공통 계정 언어를 읽고 그 언어의 Voice 를 고른다(요청 트랜잭션 안).

    회원이 없거나 언어 값이 허용 목록 밖이면 `ValueError` — 기본 언어로 대체하지 않는다
    (ADR-0023 과 같은 태도). 인프라 실패는 삼키지 않는다.
    """
    account = await read_account_locale(db, member_id)
    if account is None:
        raise ValueError("member content locale is missing or invalid")
    locale = account.content_locale
    return CallVoice(locale, await pick_voice(db, character_id=character_id, language=locale))
