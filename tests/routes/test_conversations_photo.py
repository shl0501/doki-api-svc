"""채팅 사진의 API 계약 — 응답 photo 필드와 이력 조회 왕복.

photo 는 추가 필드다(CONTRACT-0001 Change Guidelines). 사진이 없는 턴에는 null 이라
기존 클라이언트가 깨지지 않는다.
"""

from sqlalchemy import select

from app.main import app
from app.models import Character, ChattingHistory, FileStore, Media
from app.models.character.character_photo import CharacterPhoto, PhotoAccessTier, PhotoStatus

async def _seed(db, *, with_photo: bool, paid: bool = False, blurred: bool = False) -> int:
    await db.flush()
    character = Character(
        name="한소민", handle="somin", chat_enabled=True
    )
    db.add(character)
    await db.flush()

    if with_photo:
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
        db.add(
            CharacterPhoto(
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
        )
        await db.flush()
    return character.id


async def test_response_carries_photo(client, db, delegate_chat):
    delegate_chat(["나 방금 씻고 나왔어."])
    await _seed(db, with_photo=True)

    response = await client.post(
        "/api/v1/conversations/somin/messages", json={"message": "뭐해?"}
    )
    assert response.status_code == 201, response.text
    photo = response.json()["photo"]
    assert photo is not None
    assert photo["title"] == "셀카"
    assert photo["locked"] is False
    assert photo["url"].endswith("/selfie/original.png")
    assert photo["message_id"] > 0
    # 선택에만 쓰는 내부 키는 계약에 나가지 않는다.
    assert "media_id" not in photo
    assert "scenario" not in photo


async def test_paid_photo_locked_gives_web_only_the_blurred_copy(client, db, delegate_chat, monkeypatch):
    """웹에도 잠긴 사진의 원본 주소는 싣지 않는다 — 주소를 받으면 본 것이다. 흐린 사본만 간다."""
    delegate_chat(["나 방금 씻고 나왔어."])
    await _seed(db, with_photo=True, paid=True, blurred=True)

    # 웹은 통화 밖 글 채팅을 막는다(`web_free`). 이 시험은 사진 필드만 보므로 통화 중 턴으로
    # 들인다 — 통화 문 자체는 tests/routes/test_web_free.py 가 본다.
    async def in_call(*args, **kwargs):
        return None

    monkeypatch.setattr(
        "app.services.character_chat.service.web_free.guard_web_call_turn", in_call
    )

    response = await client.post(
        "/api/v1/conversations/somin/messages",
        json={"message": "뭐해?"},
        headers={"X-Client-Platform": "web"},
    )
    assert response.status_code == 201, response.text
    photo = response.json()["photo"]
    assert photo["locked"] is True
    # 웹은 사진을 0 크레딧으로 푼다 — 잠금은 그대로, 가격만 0 이다.
    assert photo["unlock_cost"] == 0
    assert photo["url"] is None
    assert photo["preview_url"].endswith("/preview0/blur.jpg")
    assert "original" not in response.text


async def test_paid_photo_locked_hides_original_url_from_app(client, db, delegate_chat):
    """앱(플랫폼 표식 없음)에도 잠긴 사진의 원본 URL 을 싣지 않는다. 이력 조회도 같다."""
    delegate_chat(["나 방금 씻고 나왔어."])
    await _seed(db, with_photo=True, paid=True)

    response = await client.post(
        "/api/v1/conversations/somin/messages", json={"message": "뭐해?"}
    )
    assert response.status_code == 201, response.text
    photo = response.json()["photo"]
    assert photo["locked"] is True
    assert photo["unlock_cost"] == 30
    assert photo["url"] is None
    # 흐린 사본이 없는 사진은 미리보기도 없다 — 클라이언트는 자리 표시만 그린다.
    assert photo["preview_url"] is None

    from app.services.client_platform import set_client_platform
    from app.services.conversation.service import photos_for_messages

    rows = list(await db.scalars(select(ChattingHistory).order_by(ChattingHistory.id)))
    photo_row = next(r for r in rows if r.message_type == "photo")
    try:
        set_client_platform("")
        app_view = await photos_for_messages(db, rows, member_id=None)
        set_client_platform("web")
        web_view = await photos_for_messages(db, rows, member_id=None)
    finally:
        set_client_platform("")
    assert app_view[photo_row.id]["locked"] is True
    assert app_view[photo_row.id]["url"] is None
    assert web_view[photo_row.id]["locked"] is True
    assert web_view[photo_row.id]["url"] is None


async def test_photo_is_null_when_none_available(client, db, delegate_chat):
    delegate_chat(["나 방금 씻고 나왔어."])
    await _seed(db, with_photo=False)

    response = await client.post(
        "/api/v1/conversations/somin/messages", json={"message": "뭐해?"}
    )
    assert response.status_code == 201, response.text
    assert response.json()["photo"] is None


async def test_photo_survives_history_reload(client, db, delegate_chat):
    delegate_chat(["나 방금 씻고 나왔어."])
    """채팅방에 다시 들어와도 사진이 남아 있어야 한다."""
    character_id = await _seed(db, with_photo=True)

    post = await client.post(
        "/api/v1/conversations/somin/messages", json={"message": "뭐해?"}
    )
    assert post.status_code == 201
    sent = post.json()["photo"]

    # dev 폴백으로 만들어진 멤버의 방을 서비스 레벨로 확인한다(GET 은 토큰 필요).
    from app.services.conversation.service import photos_for_messages

    rows = list(await db.scalars(select(ChattingHistory).order_by(ChattingHistory.id)))
    photo_rows = [r for r in rows if r.message_type == "photo"]
    assert len(photo_rows) == 1

    mapped = await photos_for_messages(db, rows, member_id=None)
    assert photo_rows[0].id in mapped
    assert mapped[photo_rows[0].id]["photo_id"] == sent["photo_id"]
    assert mapped[photo_rows[0].id]["url"] is not None
