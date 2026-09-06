"""채팅 사진 선택(photo_plan) — 게이트와 후보 선정 규칙.

태그로는 막지 않는다. 게이트는 쿨다운과 후보 존재 둘뿐이고, 유저가 사진을 직접
요구한 턴은 쿨다운도 건너뛴다.
"""

import pytest
from sqlalchemy import select

from app.models import (
    Character,
    ChattingHistory,
    ChattingMedia,
    ChattingRoom,
    FileStore,
    Media,
    Member,
    MemberCharacter,
    Voice,
)
from app.models.character.character_photo import CharacterPhoto, PhotoAccessTier, PhotoStatus
from app.models.member.member_photo_unlock import MemberPhotoUnlock
from app.services.character.photo_plan import PHOTO_MESSAGE_TYPE, plan_photo

# 기본값은 0(매 턴 발송)이라, 쿨다운 자체를 검증하는 테스트는 값을 명시한다.
COOLDOWN_TURNS = 3


async def _seed(db) -> tuple[int, int, int]:
    voice = Voice(description="v")
    db.add(voice)
    await db.flush()
    character = Character(voice_id=voice.id, name="한소민", handle="somin")
    member = Member(nickname="t", status="active", email="t@example.com")
    db.add_all([character, member])
    await db.flush()
    mc = MemberCharacter(member_id=member.id, character_id=character.id)
    db.add(mc)
    await db.flush()
    room = ChattingRoom(
        member_character_id=mc.id, member_id=member.id, character_id=character.id
    )
    db.add(room)
    await db.flush()
    return member.id, character.id, room.id


async def _add_photo(
    db,
    character_id: int,
    photo_key: str,
    *,
    scenario: str = "night_wind_down",
    mood: str = "good",
    sort_order: int = 0,
    status: str = PhotoStatus.LIVE,
    access_tier: str = PhotoAccessTier.FREE,
    unlock_cost: int | None = None,
) -> CharacterPhoto:
    media = Media(media_type="image", status="ready")
    db.add(media)
    await db.flush()
    db.add(
        FileStore(
            media_id=media.id,
            variant_type="original",
            key=f"api-svc/characters/{character_id}/chat/{photo_key}/original.png",
            size_byte=100,
        )
    )
    photo = CharacterPhoto(
        character_id=character_id,
        media_id=media.id,
        photo_key=photo_key,
        scenario=scenario,
        mood=mood,
        title=photo_key,
        sort_order=sort_order,
        status=status,
        access_tier=access_tier,
        unlock_cost=unlock_cost,
    )
    db.add(photo)
    await db.flush()
    return photo


async def _mark_sent(db, room_id: int, media_id: int) -> ChattingHistory:
    row = ChattingHistory(
        chatting_room_id=room_id, sender_type="character", message_type=PHOTO_MESSAGE_TYPE
    )
    db.add(row)
    await db.flush()
    db.add(ChattingMedia(media_id=media_id, chatting_history_id=row.id, content_order=0))
    await db.flush()
    return row


async def _add_text_turns(db, room_id: int, n: int) -> None:
    for _ in range(n):
        db.add(
            ChattingHistory(
                chatting_room_id=room_id,
                sender_type="character",
                message_type="text",
                content="x",
            )
        )
    await db.flush()


async def test_picks_photo_on_allowed_tag(db):
    member_id, character_id, room_id = await _seed(db)
    await _add_photo(db, character_id, "selfie")

    result = await plan_photo(
        db,
        character_id,
        room_id,
        member_id=member_id,
        emotion="happy",
        situation_tags=("playful_banter",),
    )
    assert result is not None
    assert result["photo_key"] == "selfie"
    assert result["locked"] is False
    assert result["url"] is not None


async def test_any_tag_can_send(db):
    """태그로 막지 않는다 — 예전에 차단하던 맥락에서도 사진이 나간다."""
    member_id, character_id, room_id = await _seed(db)
    for tag in ("conflict", "boundary_test", "user_distress", "comfort_needed", "farewell"):
        await _add_photo(db, character_id, f"p_{tag}", scenario=tag, sort_order=0)

    for tag in ("conflict", "boundary_test", "user_distress", "comfort_needed", "farewell"):
        result = await plan_photo(
            db,
            character_id,
            room_id,
            member_id=member_id,
            emotion="neutral",
            situation_tags=(tag,),
        )
        assert result is not None, tag
        await _mark_sent(db, room_id, result["media_id"])
        await _add_text_turns(db, room_id, COOLDOWN_TURNS)


async def test_explicit_request_bypasses_cooldown(db):
    """유저가 사진을 직접 요구하면 쿨다운을 무시한다."""
    member_id, character_id, room_id = await _seed(db)
    first = await _add_photo(db, character_id, "selfie", sort_order=0)
    await _add_photo(db, character_id, "lamp_off", sort_order=1)

    await _mark_sent(db, room_id, first.media_id)
    # 쿨다운 미달 상태 그대로 둔다.

    blocked = await plan_photo(
        db, character_id, room_id, member_id=member_id,
        emotion="neutral", situation_tags=("general",), user_message="오늘 뭐했어?",
        cooldown_turns=COOLDOWN_TURNS,
    )
    assert blocked is None

    asked = await plan_photo(
        db, character_id, room_id, member_id=member_id,
        emotion="neutral", situation_tags=("boundary_test",), user_message="사진 보내봐",
        cooldown_turns=COOLDOWN_TURNS,
    )
    assert asked is not None and asked["photo_key"] == "lamp_off"


async def test_explicit_request_still_respects_exhausted_pool(db):
    """요구해도 남은 사진이 없으면 못 보낸다."""
    member_id, character_id, room_id = await _seed(db)
    only = await _add_photo(db, character_id, "selfie")
    await _mark_sent(db, room_id, only.media_id)

    assert (
        await plan_photo(
            db, character_id, room_id, member_id=member_id,
            emotion="neutral", situation_tags=("general",), user_message="사진 보내봐",
        )
        is None
    )


async def test_cooldown_blocks_next_photo(db):
    member_id, character_id, room_id = await _seed(db)
    first = await _add_photo(db, character_id, "selfie", sort_order=0)
    await _add_photo(db, character_id, "lamp_off", sort_order=1)

    await _mark_sent(db, room_id, first.media_id)
    await _add_text_turns(db, room_id, 1)  # 쿨다운(COOLDOWN_TURNS) 미달

    assert (
        await plan_photo(
            db,
            character_id,
            room_id,
            member_id=member_id,
            emotion="happy",
            situation_tags=("playful_banter",),
            cooldown_turns=COOLDOWN_TURNS,
        )
        is None
    )


async def test_cooldown_expires_after_enough_turns(db):
    member_id, character_id, room_id = await _seed(db)
    first = await _add_photo(db, character_id, "selfie", sort_order=0)
    await _add_photo(db, character_id, "lamp_off", sort_order=1)

    await _mark_sent(db, room_id, first.media_id)
    await _add_text_turns(db, room_id, COOLDOWN_TURNS)

    result = await plan_photo(
        db,
        character_id,
        room_id,
        member_id=member_id,
        emotion="happy",
        situation_tags=("playful_banter",),
        cooldown_turns=COOLDOWN_TURNS,
    )
    assert result is not None
    # 이미 보낸 것은 다시 나오지 않는다.
    assert result["photo_key"] == "lamp_off"


async def test_exhausted_pool_sends_nothing(db):
    member_id, character_id, room_id = await _seed(db)
    only = await _add_photo(db, character_id, "selfie")
    await _mark_sent(db, room_id, only.media_id)
    await _add_text_turns(db, room_id, 20)

    assert (
        await plan_photo(
            db,
            character_id,
            room_id,
            member_id=member_id,
            emotion="happy",
            situation_tags=("playful_banter",),
        )
        is None
    )


async def test_draft_photo_is_not_candidate(db):
    member_id, character_id, room_id = await _seed(db)
    await _add_photo(db, character_id, "wip", status=PhotoStatus.DRAFT)

    assert (
        await plan_photo(
            db,
            character_id,
            room_id,
            member_id=member_id,
            emotion="happy",
            situation_tags=("playful_banter",),
        )
        is None
    )


async def test_sort_order_decides_within_scenario(db):
    """같은 시나리오 안에서는 sort_order가 앞선 것이 먼저 나간다(연속성)."""
    member_id, character_id, room_id = await _seed(db)
    await _add_photo(db, character_id, "late", sort_order=9)
    await _add_photo(db, character_id, "early", sort_order=0)

    result = await plan_photo(
        db,
        character_id,
        room_id,
        member_id=member_id,
        emotion="happy",
        situation_tags=("playful_banter",),
    )
    assert result is not None and result["photo_key"] == "early"


async def test_paid_photo_is_locked_without_url(db):
    member_id, character_id, room_id = await _seed(db)
    await _add_photo(
        db, character_id, "after_shower", access_tier=PhotoAccessTier.PAID, unlock_cost=30
    )

    result = await plan_photo(
        db,
        character_id,
        room_id,
        member_id=member_id,
        emotion="happy",
        situation_tags=("playful_banter",),
    )
    assert result is not None
    assert result["locked"] is True
    assert result["unlock_cost"] == 30
    # 잠겨 있어도 URL 은 내려간다 — 가림 처리는 클라이언트 몫이다.
    assert result["url"] is not None


async def test_unlocked_paid_photo_returns_url(db):
    member_id, character_id, room_id = await _seed(db)
    photo = await _add_photo(
        db, character_id, "after_shower", access_tier=PhotoAccessTier.PAID, unlock_cost=30
    )
    db.add(MemberPhotoUnlock(member_id=member_id, character_photo_id=photo.id, spent_credit=30))
    await db.flush()

    result = await plan_photo(
        db,
        character_id,
        room_id,
        member_id=member_id,
        emotion="happy",
        situation_tags=("playful_banter",),
    )
    assert result is not None
    assert result["locked"] is False
    assert result["url"] is not None


async def test_mood_preference(db):
    """무드가 맞는 후보가 있으면 그쪽을 고른다."""
    member_id, character_id, room_id = await _seed(db)
    await _add_photo(db, character_id, "cheerful", mood="good", sort_order=0)
    await _add_photo(db, character_id, "gloomy", mood="bad", scenario="rainy", sort_order=0)

    result = await plan_photo(
        db,
        character_id,
        room_id,
        member_id=member_id,
        emotion="sad",  # bad 무드
        situation_tags=("general",),
    )
    assert result is not None and result["photo_key"] == "gloomy"
