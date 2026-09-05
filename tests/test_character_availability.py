"""내보낼 준비가 됐는가는 계산이 아니라 값이다(ADR-0017).

이 파일은 원래 `is_chat_ready` 술어를 검사했다 — `character_chapter` 사본이 1~3번
CHAPTER + 4번 FREE_CHAT 편성이고 `synced_at` 이 찍혔는지. 그 술어는 삭제됐다. 사본에
쓰는 프로덕션 경로가 없어서 아무도 만족시킬 수 없는 조건이었고, 2026-09-05 dev 스트리밍이
그것 때문에 전량 409 로 막혔다.

이제 검사할 것은 플래그 두 개뿐이라, 편성이 어떻든 답이 달라지지 않는다는 것까지 함께
고정한다.
"""

import pytest

from app.models import Character, Voice
from app.models.character.character_chapter import CharacterChapter
from app.services.character import availability

pytestmark = pytest.mark.asyncio


async def _character(db, **overrides) -> Character:
    voice = Voice(description="test voice")
    db.add(voice)
    await db.flush()
    character = Character(voice_id=voice.id, name="비비안", handle="vivian", **overrides)
    db.add(character)
    await db.flush()
    return character


async def test_new_character_starts_with_chat_off(db):
    """새 캐릭터는 꺼진 채로 태어난다.

    chat-svc 에 콘텐츠가 발행되지 않았는데 켜져 있으면 위임이 저쪽 404 로 떨어져
    사용자에게 502 가 간다. `is_active` 와 같은 이유다.
    """
    character = await _character(db)
    assert character.chat_enabled is False
    assert await availability.chat_allowed(db, character.id) is False


async def test_chat_allowed_follows_the_flag(db):
    on = await _character(db, chat_enabled=True)
    assert await availability.chat_allowed(db, on.id) is True

    on.chat_enabled = False
    await db.flush()
    assert await availability.chat_allowed(db, on.id) is False


async def test_call_allowed_follows_its_own_flag(db):
    character = await _character(db, chat_enabled=True)
    assert await availability.call_allowed(db, character.id) is True

    character.call_enabled = False
    await db.flush()
    assert await availability.call_allowed(db, character.id) is False
    # 두 축은 독립이다 — 통화를 닫아도 채팅은 그대로다.
    assert await availability.chat_allowed(db, character.id) is True


async def test_unknown_character_is_not_allowed(db):
    assert await availability.chat_allowed(db, 9999) is False
    assert await availability.call_allowed(db, 9999) is False


async def test_chapter_ledger_shape_no_longer_decides(db):
    """원장이 어떤 모양이든 게이트는 플래그만 본다.

    예전 술어라면 아래 원장은 전부 실패했다 — 1번이 없고, 번호가 연속이 아니고,
    `synced_at` 도 없다. 그 모양이 다시 게이트로 승격되지 않도록 고정한다.
    """
    character = await _character(db, chat_enabled=True)
    db.add_all(
        [
            CharacterChapter(
                character_id=character.id,
                number=2,
                mode="CHAPTER",
                entry_stage="ACQUAINTANCE",
                title="",
                goal="",
                turn_limit=15,
                chat_chapter_revision=None,
                synced_at=None,
            ),
            CharacterChapter(
                character_id=character.id,
                number=7,
                mode="FREE_CHAT",
                entry_stage="DATING",
                title="통화",
                goal="통화",
                turn_limit=None,
                chat_chapter_revision=None,
                synced_at=None,
            ),
        ]
    )
    await db.flush()

    assert await availability.chat_allowed(db, character.id) is True

    character.chat_enabled = False
    await db.flush()
    assert await availability.chat_allowed(db, character.id) is False
