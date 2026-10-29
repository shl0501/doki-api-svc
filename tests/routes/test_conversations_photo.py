"""채팅 사진의 이력 계약 — 이미 저장된 사진 행을 이력 GET 이 어떻게 돌려주는가.

새 사진 행을 만드는 경로는 없다(옛 `POST /conversations/{ref}/messages` 은퇴, 2026-10-29).
그 전에 저장된 행(`chatting_history.message_type='photo'` + `chatting_media`)은 남아 있으므로
이력 GET 의 `messages[].photo` 와 잠금 판정은 그대로 고정한다.
"""

from sqlalchemy import select

from app.models import Character, ChattingHistory, FileStore, Media, Member
from app.models.character.character_photo import CharacterPhoto, PhotoAccessTier, PhotoStatus
from app.models.chatting.chatting_media import ChattingMedia
from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member_character import MemberCharacter
from app.models.member.member_photo_unlock import MemberPhotoUnlock
from app.services.auth import create_access_token

MEMBER_ID = 1


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(MEMBER_ID)}"}


async def _seed(db, *, paid: bool = False, blurred: bool = False) -> tuple[int, int, int]:
    """방 하나에 대화 글 한 줄과 사진 행 하나. (character_id, photo_id, photo_row_id)."""
    db.add(Member(id=MEMBER_ID, status="active"))
    character = Character(name="한소민", handle="somin", chat_enabled=True)
    db.add(character)
    await db.flush()
    db.add(MemberCharacter(id=1, member_id=MEMBER_ID, character_id=character.id))
    room = ChattingRoom(member_character_id=1, member_id=MEMBER_ID, character_id=character.id)
    db.add(room)

    media = Media(media_type="image", status="ready")
    db.add(media)
    await db.flush()
    db.add(
        FileStore(
            media_id=media.id,
            variant_type="original",
            key="api-svc/characters/1/chat/selfie/original.png",
            size_byte=100,
        )
    )
    if blurred:
        db.add(
            FileStore(
                media_id=media.id,
                variant_type="thumb_blur",
                key="api-svc/public/characters/1/preview0/blur.jpg",
                size_byte=10,
            )
        )
    photo = CharacterPhoto(
        character_id=character.id,
        media_id=media.id,
        photo_key="selfie",
        scenario="night_wind_down",
        mood="good",
        title="셀카",
        sort_order=0,
        status=PhotoStatus.LIVE,
        access_tier=PhotoAccessTier.PAID if paid else PhotoAccessTier.FREE,
        unlock_cost=30 if paid else None,
    )
    db.add(photo)
    db.add(
        ChattingHistory(
            chatting_room_id=room.id, sender_type="character", message_type="text",
            content="나 방금 씻고 나왔어.",
        )
    )
    await db.flush()
    photo_row = ChattingHistory(
        chatting_room_id=room.id, sender_type="character", message_type="photo", content="셀카"
    )
    db.add(photo_row)
    await db.flush()
    db.add(ChattingMedia(media_id=media.id, chatting_history_id=photo_row.id, content_order=0))
    await db.flush()
    return character.id, photo.id, photo_row.id


async def _history(client, character_id: int, headers: dict[str, str] | None = None):
    response = await client.get(
        f"/api/v1/conversations/{character_id}/messages", headers={**_auth(), **(headers or {})}
    )
    assert response.status_code == 200, response.text
    return response


async def test_history_restores_a_stored_photo_row(client, db):
    character_id, photo_id, photo_row_id = await _seed(db)

    messages = (await _history(client, character_id)).json()["messages"]

    assert [m["message_type"] for m in messages] == ["text", "photo"]
    assert messages[0]["photo"] is None
    photo = messages[1]["photo"]
    assert photo["message_id"] == photo_row_id == messages[1]["id"]
    assert photo["photo_id"] == photo_id
    assert photo["title"] == "셀카"
    assert photo["locked"] is False
    assert photo["url"].endswith("/selfie/original.png")
    # 선택에만 쓰던 내부 키는 계약에 나가지 않는다.
    assert "media_id" not in photo
    assert "scenario" not in photo


async def test_locked_photo_hides_original_url_from_app(client, db):
    """앱(플랫폼 표식 없음)에 잠긴 사진의 원본 URL 을 싣지 않는다."""
    character_id, _, _ = await _seed(db, paid=True)

    response = await _history(client, character_id)

    photo = response.json()["messages"][1]["photo"]
    assert photo["locked"] is True
    assert photo["unlock_cost"] == 30
    assert photo["url"] is None
    # 흐린 사본이 없는 사진은 미리보기도 없다 — 클라이언트는 자리 표시만 그린다.
    assert photo["preview_url"] is None
    assert "original.png" not in response.text


async def test_locked_photo_gives_web_only_the_blurred_copy(client, db):
    """웹에도 잠긴 사진의 원본 주소는 싣지 않는다 — 주소를 받으면 본 것이다. 흐린 사본만 간다."""
    character_id, _, _ = await _seed(db, paid=True, blurred=True)

    response = await _history(client, character_id, {"X-Client-Platform": "web"})

    photo = response.json()["messages"][1]["photo"]
    assert photo["locked"] is True
    # 웹은 사진을 0 크레딧으로 푼다 — 잠금은 그대로, 가격만 0 이다.
    assert photo["unlock_cost"] == 0
    assert photo["url"] is None
    assert photo["preview_url"].endswith("/preview0/blur.jpg")
    assert "original" not in response.text


async def test_unlocked_photo_is_reopened_at_read_time(client, db):
    """잠금은 조회 시점에 다시 판정한다. 보낼 때 잠겼어도 해금한 뒤에는 원본 주소가 간다."""
    character_id, photo_id, _ = await _seed(db, paid=True)
    db.add(MemberPhotoUnlock(member_id=MEMBER_ID, character_photo_id=photo_id, spent_credit=30))
    await db.flush()

    photo = (await _history(client, character_id)).json()["messages"][1]["photo"]

    assert photo["locked"] is False
    assert photo["url"].endswith("/selfie/original.png")
    assert photo["preview_url"] is None
    rows = list(await db.scalars(select(ChattingHistory).order_by(ChattingHistory.id)))
    assert [r.message_type for r in rows] == ["text", "photo"]
