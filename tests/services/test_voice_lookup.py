"""통합 계정 언어에서 통화 locale과 Voice를 함께 결정한다."""

import uuid

import pytest
from sqlalchemy import event, inspect, text
from sqlalchemy.exc import OperationalError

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


async def _seed(db, *, preferred_locale: str | None = None, languages: dict[str, uuid.UUID] | None):
    db.add(Member(id=1, status="active", preferred_locale=preferred_locale))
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


async def set_legacy_content_locale(db, *, member_id: int, locale: str):
    """Plant a real deprecated column value on a Stage B database, never an ORM attribute."""
    columns = await db.run_sync(lambda session: inspect(session.connection()).get_columns("member"))
    if not any(column["name"] == "content_locale" for column in columns):
        await db.execute(text(
            "ALTER TABLE member ADD COLUMN content_locale VARCHAR(16) NOT NULL DEFAULT 'ko'"
        ))
    await db.execute(
        text("UPDATE member SET content_locale = :locale WHERE id = :member_id"),
        {"member_id": member_id, "locale": locale},
    )


@pytest.mark.parametrize("preferred_locale, locale, expected_voice", [
    ("ko-KR", "ko", KO_VOICE), ("en-US", "en", EN_VOICE),
    ("ja-JP", "ja", JA_VOICE), ("hi-IN", "hi", HI_VOICE),
])
async def test_account_selection_picks_the_matching_voice_and_session_locale(
    db, preferred_locale, locale, expected_voice,
):
    await _seed(db, preferred_locale=preferred_locale, languages={
        "ko": KO_VOICE, "en": EN_VOICE, "ja": JA_VOICE, "hi": HI_VOICE,
    })

    voice = await resolve_call_voice(db, member_id=1, character_id=1)

    assert voice == CallVoice(locale, str(expected_voice))
    assert voice.session_fields() == {"voiceId": str(expected_voice), "locale": locale}


async def test_default_content_locale_picks_the_korean_row(db):
    await _seed(db, languages={"ko": KO_VOICE, "en": EN_VOICE})

    assert await resolve_call_voice(db, member_id=1, character_id=1) == CallVoice("ko", str(KO_VOICE))


@pytest.mark.parametrize("preferred_locale, locale", [("en-US", "en"), ("hi-IN", "hi")])
async def test_missing_language_row_is_rejected_with_the_available_languages(db, preferred_locale, locale):
    await _seed(db, preferred_locale=preferred_locale, languages={"ko": KO_VOICE})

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
    await _seed(db, languages=None)

    with pytest.raises(VoiceLanguageUnavailable) as error:
        await pick_voice(db, character_id=1, language="ko")

    assert error.value.available == []


async def test_missing_member_does_not_fall_back_to_a_default_language(db):
    """언어 조회 실패는 ADR-0023 대로 기본 언어로 대체하지 않는다."""
    await _seed(db, languages={"ko": KO_VOICE})

    with pytest.raises(ValueError):
        await resolve_call_voice(db, member_id=999, character_id=1)


@pytest.mark.parametrize("preferred_locale, legacy_locale, locale, expected_voice", [
    ("hi-IN", "ko", "hi", HI_VOICE), ("en-US", "ja", "en", EN_VOICE),
    ("ko-KR", "hi", "ko", KO_VOICE),
])
async def test_stage_b_selection_ignores_real_conflicting_legacy_column(
    db, preferred_locale, legacy_locale, locale, expected_voice,
):
    await _seed(db, preferred_locale=preferred_locale, languages={
        "ko": KO_VOICE, "en": EN_VOICE, "ja": JA_VOICE, "hi": HI_VOICE,
    })
    await set_legacy_content_locale(db, member_id=1, locale=legacy_locale)

    voice = await resolve_call_voice(db, member_id=1, character_id=1)
    assert voice == CallVoice(locale, str(expected_voice))
    assert voice.session_fields() == {"voiceId": str(expected_voice), "locale": locale}
    assert (await db.execute(text(
        "SELECT preferred_locale, content_locale FROM member WHERE id = 1"
    ))).one() == (preferred_locale, legacy_locale)


@pytest.mark.parametrize("legacy_locale", ["en", "ja", "hi"])
async def test_stage_b_unset_account_ignores_real_nondefault_legacy_column(db, legacy_locale):
    await _seed(db, languages={"ko": KO_VOICE, "en": EN_VOICE, "ja": JA_VOICE, "hi": HI_VOICE})
    await set_legacy_content_locale(db, member_id=1, locale=legacy_locale)

    assert await resolve_call_voice(db, member_id=1, character_id=1) == CallVoice("ko", str(KO_VOICE))
    assert (await db.execute(text(
        "SELECT preferred_locale, content_locale FROM member WHERE id = 1"
    ))).one() == (None, legacy_locale)


async def test_account_query_failure_stops_voice_selection_without_korean_fallback(db):
    await _seed(db, preferred_locale="hi-IN", languages={"ko": KO_VOICE, "hi": HI_VOICE})
    queries = []

    def fail_account_query(conn, cursor, statement, parameters, context, executemany):
        queries.append(statement)
        if "FROM member" in statement:
            raise OperationalError(statement, parameters, RuntimeError("test storage unavailable"))

    engine = db.bind.sync_engine
    event.listen(engine, "before_cursor_execute", fail_account_query)
    try:
        with pytest.raises(OperationalError):
            await resolve_call_voice(db, member_id=1, character_id=1)
    finally:
        event.remove(engine, "before_cursor_execute", fail_account_query)
    assert len(queries) == 1
