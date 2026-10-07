"""통화 언어(계정 콘텐츠 언어) + Voice 선택 규칙 하나(ADR-0025)."""

import uuid

import pytest

from app.models import Character, CharacterVoice, CharacterVoiceLanguage, Member
from app.services.character.voice_lookup import (
    CallVoice,
    VoiceLanguageUnavailable,
    pick_voice,
    resolve_call_voice,
)

pytestmark = pytest.mark.asyncio

KO_VOICE = uuid.UUID("61a12029-bc92-4753-97b5-1eb3c71b962c")
EN_VOICE = uuid.UUID("7c1f8f3e-2a6b-4d1c-9e5f-0b2a4c6d8e10")
JA_VOICE = uuid.UUID("22222222-2222-4222-8222-222222222222")
HI_VOICE = uuid.UUID("33333333-3333-4333-8333-333333333333")


async def _seed(db, *, locale: str, languages: dict[str, uuid.UUID] | None):
    db.add(Member(id=1, status="active", content_locale=locale))
    voice_id = None
    if languages is not None:
        db.add(CharacterVoice(id=1, name="vivian"))
        db.add_all(
            [
                CharacterVoiceLanguage(character_voice_id=1, language=tag, voice_id=value)
                for tag, value in languages.items()
            ]
        )
        voice_id = 1
    db.add(Character(id=1, name="Vivian", handle="vivian", chat_enabled=True, voice_id=voice_id))
    await db.flush()


@pytest.mark.parametrize("locale, expected_voice", [
    ("ko", KO_VOICE), ("en", EN_VOICE), ("ja", JA_VOICE), ("hi", HI_VOICE),
])
async def test_picks_the_voice_row_of_the_account_content_locale(db, locale, expected_voice):
    await _seed(db, locale=locale, languages={
        "ko": KO_VOICE, "en": EN_VOICE, "ja": JA_VOICE, "hi": HI_VOICE,
    })
    (await db.get(Member, 1)).preferred_locale = "en-US"
    await db.flush()

    voice = await resolve_call_voice(db, member_id=1, character_id=1)

    assert voice == CallVoice(locale, str(expected_voice))
    assert voice.session_fields() == {"voiceId": str(expected_voice), "locale": locale}


async def test_default_content_locale_picks_the_korean_row(db):
    await _seed(db, locale="ko", languages={"ko": KO_VOICE, "en": EN_VOICE})

    assert await resolve_call_voice(db, member_id=1, character_id=1) == CallVoice("ko", str(KO_VOICE))


@pytest.mark.parametrize("locale", ["en", "hi"])
async def test_missing_language_row_is_rejected_with_the_available_languages(db, locale):
    await _seed(db, locale=locale, languages={"ko": KO_VOICE})

    with pytest.raises(VoiceLanguageUnavailable) as error:
        await resolve_call_voice(db, member_id=1, character_id=1)

    assert error.value.locale == locale
    assert error.value.available == ["ko"]
    http = error.value.http_error()
    assert http.status_code == 409
    assert http.detail == {
        "code": "VOICE_LANGUAGE_NOT_AVAILABLE",
        "retryable": False,
        "locale": locale,
        "available": ["ko"],
    }


async def test_character_without_a_bundle_is_rejected_the_same_way(db):
    """묶음이 NULL 이어도 특례 없이 409 — "자막만" 폴백은 없다."""
    await _seed(db, locale="ko", languages=None)

    with pytest.raises(VoiceLanguageUnavailable) as error:
        await pick_voice(db, character_id=1, language="ko")

    assert error.value.available == []


async def test_missing_member_does_not_fall_back_to_a_default_language(db):
    """언어 조회 실패는 ADR-0023 대로 기본 언어로 대체하지 않는다."""
    await _seed(db, locale="ko", languages={"ko": KO_VOICE})

    with pytest.raises(ValueError):
        await resolve_call_voice(db, member_id=999, character_id=1)
