"""웹 무료 규칙(`services.web_free`) — 웹만 바뀌고 앱은 그대로인지.

보려는 것:

- 웹: 채팅 사진은 0 크레딧. 그래도 해금 행은 남고, 하루 상한을 넘으면 429
  `DAILY_FREE_UNLOCK_LIMIT_REACHED`.
- 특별행동(2026-10-21, 웹·앱 같게): 여자친구 전에는 전부 잠기고, 여자친구에게 private 가 아닌
  탭은 행 없이 열려 있다. private 는 `price.private_action_cost` 로 판다.
- 웹: private 특별행동·유료 숏츠는 돈을 받는다. 해외 무료 스위치가 켜져 있어도다.
- 웹: "너에게만" 글은 여자친구 단계 없이 구매만으로 열린다.
- 웹: 통화 밖 글 채팅은 403 `TEXT_CHAT_DISABLED`, 통화 답장은 하루 상한(429).
- 앱(헤더 없음): 위의 어느 것도 바뀌지 않는다.
"""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.api.routes import conversation_stream
from app.api.routes.conversation_stream import get_stream_member_id
from app.config import get_settings
from app.main import app
from app.models.character.character import Character
from app.models.character.character_photo import CharacterPhoto, PhotoAccessTier, PhotoStatus
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.video_chatting import VideoChatting
from app.models.credit.credit_history import CreditHistory
from app.models.credit.product import MemberProductPurchase
from app.models.credit.special_clip_entitlement import MemberSpecialClipEntitlement
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.models.member.member_photo_unlock import MemberPhotoUnlock
from app.services import web_free
from app.services.chatting_room import get_or_create_room
from app.services.credit import get_balance
from app.services.credit.ledger import grant_credits
from tests.app_settings_seed import set_app_setting
from tests.routes.test_gallery_api import _post, _seed_exclusive
from tests.routes.test_product_purchase_api import _auth, _catalog
from tests.routes.test_public_character_assets import _seed_clip

WEB = {"X-Client-Platform": "web"}
ANDROID = {"X-Client-Platform": "android"}
# 국가 헤더는 CloudFront 가 붙인 것으로 믿는다 — 위조 차단은 ALB 규칙(infra) 몫이라 여기서 보지 않는다.
US = {"CloudFront-Viewer-Country": "US"}


async def _count(db, model, *where) -> int:
    return await db.scalar(select(func.count()).select_from(model).where(*where))


# ── 하루 경계 ─────────────────────────────────────────────────────


def test_day_starts_at_kst_midnight():
    # 한국 10/7 08:59 → 그날 자정(10/6 15:00 UTC)부터 센다.
    assert web_free.kst_day_start(
        datetime(2026, 10, 6, 23, 59, tzinfo=timezone.utc)
    ) == datetime(2026, 10, 6, 15, 0, tzinfo=timezone.utc)
    # 한국 10/7 00:00 정각은 새 날이다.
    assert web_free.kst_day_start(
        datetime(2026, 10, 6, 15, 0, tzinfo=timezone.utc)
    ) == datetime(2026, 10, 6, 15, 0, tzinfo=timezone.utc)
    assert web_free.kst_day_start(
        datetime(2026, 10, 6, 14, 59, tzinfo=timezone.utc)
    ) == datetime(2026, 10, 5, 15, 0, tzinfo=timezone.utc)


# ── 채팅 사진 ─────────────────────────────────────────────────────


async def _paid_photos(db, n: int = 1) -> list[int]:
    db.add_all(
        [
            Character(id=7, name="한소민", handle="somin", chat_enabled=True, is_active=True),
            Member(id=1, status="active"),
        ]
    )
    ids = []
    for i in range(n):
        media = Media(media_type="image", status="ready")
        db.add(media)
        await db.flush()
        db.add(FileStore(media_id=media.id, variant_type="original", key=f"photo/{i}.png", size_byte=1))
        photo = CharacterPhoto(
            character_id=7, media_id=media.id, photo_key=f"p{i}", scenario="home",
            access_tier=PhotoAccessTier.PAID, unlock_cost=30, status=PhotoStatus.LIVE,
        )
        db.add(photo)
        await db.flush()
        ids.append(photo.id)
    await grant_credits(db, member_id=1, paid=100, bonus=0)
    await db.commit()
    return ids


async def _unlock_photo(client, photo_id: int, headers: dict, *, price: int, key: str):
    return await client.post(
        f"/api/v1/characters/7/photos/{photo_id}/unlock",
        headers={**_auth(1), "Idempotency-Key": key, **headers},
        json={"expected_credit_price": price},
    )


async def test_web_photo_unlock_is_free_but_leaves_a_row(client, db):
    (photo_id,) = await _paid_photos(db)

    listed = await client.get("/api/v1/characters/7/photos", headers={**_auth(1), **WEB})
    photo = listed.json()["photos"][0]
    assert photo["locked"] is True, "가격만 0 이다 — 해금 전에는 잠겨 있다"
    assert photo["unlock_cost"] == 0

    stale = await _unlock_photo(client, photo_id, WEB, price=30, key="web-photo-0")
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "PRICE_CHANGED"
    assert stale.json()["detail"]["credit_price"] == 0

    unlocked = await _unlock_photo(client, photo_id, WEB, price=0, key="web-photo-1")
    assert unlocked.status_code == 200, unlocked.text
    assert unlocked.json()["spent_credit"] == 0
    assert unlocked.json()["url"]
    assert (await get_balance(db, 1))[0] == 100
    row = await db.scalar(select(MemberPhotoUnlock))
    assert (row.spent_credit, row.credit_history_id) == (0, None)
    assert await _count(db, CreditHistory, CreditHistory.reference_type == "member_photo_unlock") == 0

    again = await client.get("/api/v1/characters/7/photos", headers={**_auth(1), **WEB})
    assert again.json()["photos"][0]["locked"] is False


async def test_web_photo_unlock_stops_at_the_daily_cap(client, db):
    first, second, third = await _paid_photos(db, 3)
    await set_app_setting(db, "web.daily_free_photo_unlocks", "2")
    await db.commit()

    assert (await _unlock_photo(client, first, WEB, price=0, key="cap-photo-1")).status_code == 200
    assert (await _unlock_photo(client, second, WEB, price=0, key="cap-photo-2")).status_code == 200
    # 이미 푼 사진을 다시 요청하면 상한과 상관없이 그대로 준다.
    assert (await _unlock_photo(client, first, WEB, price=0, key="cap-photo-1")).status_code == 200

    blocked = await _unlock_photo(client, third, WEB, price=0, key="cap-photo-3")
    assert blocked.status_code == 429
    assert blocked.json()["detail"] == {
        "code": "DAILY_FREE_UNLOCK_LIMIT_REACHED", "kind": "photo", "limit": 2, "used": 2,
    }
    assert await _count(db, MemberPhotoUnlock) == 2


async def test_yesterdays_free_photo_unlocks_do_not_count(client, db):
    first, second = await _paid_photos(db, 2)
    await set_app_setting(db, "web.daily_free_photo_unlocks", "1")
    db.add(
        MemberPhotoUnlock(
            member_id=1, character_photo_id=first, spent_credit=0,
            unlocked_at=web_free.kst_day_start() - timedelta(minutes=1),
        )
    )
    await db.commit()

    assert (await _unlock_photo(client, second, WEB, price=0, key="today-photo-1")).status_code == 200


async def test_app_photo_unlock_is_still_charged(client, db):
    (photo_id,) = await _paid_photos(db)
    await set_app_setting(db, "web.daily_free_photo_unlocks", "0")
    await db.commit()

    listed = await client.get("/api/v1/characters/7/photos", headers=_auth(1))
    assert listed.json()["photos"][0]["unlock_cost"] == 30

    unlocked = await _unlock_photo(client, photo_id, {}, price=30, key="app-photo-1")
    assert unlocked.status_code == 200
    assert unlocked.json()["spent_credit"] == 30
    assert (await get_balance(db, 1))[0] == 70


# ── 특별행동 ──────────────────────────────────────────────────────


async def _paid_clips(db, *categories: str, girlfriend: bool = True):
    db.add(Character(id=92, name="Minji", is_active=False))
    await db.flush()
    clips = []
    for i, category in enumerate(categories):
        clip = await _seed_clip(
                db, 92, f"paid_{category}_{i}", play_type="action", label=f"유료 {i}",
                title=f"유료 {i}", status="live", access_tier="paid", audience_rating="ALL",
                action_category=category,
        )
        # id 만 들고 다닌다 — 라우트가 실패 뒤 rollback 하면 같은 세션의 행이 만료된다.
        clips.append(clip.id)
    db.add(Member(id=1, status="active"))
    await db.flush()
    # 특별행동은 여자친구에게만 열린다(2026-10-21).
    db.add(
        MemberCharacter(member_id=1, character_id=92, cleared_stage_count=3 if girlfriend else 1)
    )
    await db.flush()
    await grant_credits(db, member_id=1, paid=0, bonus=50)
    await db.commit()
    return clips


async def _listed(client, headers: dict) -> dict[str, dict]:
    body = (
        await client.get("/api/v1/characters/92/special-clips?stage=1", headers={**_auth(1), **headers})
    ).json()
    return {item["asset_ref"]: item for item in body["actions"]}


async def _buy_clip(client, clip_id: int, headers: dict, *, price: int, key: str):
    return await client.post(
        f"/api/v1/characters/92/special-clips/clip:{clip_id}/purchase",
        headers={**_auth(1), "Idempotency-Key": key, **headers},
        json={"expected_credit_price": price},
    )


async def test_girlfriend_non_private_special_clip_is_open_without_a_row(client, db):
    """여자친구에게 private 가 아닌 탭은 access_tier 와 무관하게 열려 있다(웹·앱 같게)."""
    (clip,) = await _paid_clips(db, "aegyo")

    for headers in (WEB, ANDROID):
        item = (await _listed(client, headers))[f"clip:{clip}"]
        assert item["locked"] is False and item["owned"] is True
        assert item["lock_reason"] is None
        assert item["credit_price"] is None
        assert item["url"]

    # 앱이 혹시 구매를 불러도 차감·기록 없이 성공이다.
    bought = await _buy_clip(client, clip, WEB, price=0, key="web-clip-1")
    assert bought.status_code == 200, bought.text
    body = bought.json()
    assert body["entitlement_id"] == 0
    assert body["credit_price"] == 0
    assert body["balance"] == 50
    assert await _count(db, MemberSpecialClipEntitlement) == 0


async def test_special_clips_are_all_locked_before_girlfriend(client, db):
    first, second = await _paid_clips(db, "aegyo", "private", girlfriend=False)

    body = (
        await client.get("/api/v1/characters/92/special-clips?stage=1", headers={**_auth(1), **WEB})
    ).json()
    assert body["girlfriend"] is False
    assert body["locked_reason"] == "girlfriend_required"
    for item in body["actions"]:
        assert item["locked"] is True
        assert item["lock_reason"] == "girlfriend_required"
        assert item["url"] is None and item["asset_id"] is None
        assert item["credit_price"] is None
        assert item["owned"] is False

    blocked = await _buy_clip(client, second, WEB, price=10, key="before-gf-1")
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == {"code": "GIRLFRIEND_REQUIRED"}
    assert await _count(db, MemberSpecialClipEntitlement) == 0
    assert (await get_balance(db, 1))[0] == 50


async def test_web_private_special_clip_is_still_charged(client, db):
    (clip,) = await _paid_clips(db, "private")

    body = (
        await client.get("/api/v1/characters/92/special-clips?stage=1", headers={**_auth(1), **WEB})
    ).json()
    assert body["girlfriend"] is True and body["locked_reason"] is None
    item = (await _listed(client, WEB))[f"clip:{clip}"]
    assert item["credit_price"] == 10
    assert item["lock_reason"] == "purchase_required"

    free_try = await _buy_clip(client, clip, WEB, price=0, key="private-0")
    assert free_try.status_code == 409
    assert free_try.json()["detail"]["code"] == "PRICE_CHANGED"

    bought = await _buy_clip(client, clip, WEB, price=10, key="private-1")
    assert bought.status_code == 200
    assert bought.json()["credit_price"] == 10
    assert bought.json()["balance"] == 40


async def test_app_private_special_clip_is_charged_at_the_private_price(client, db):
    (clip,) = await _paid_clips(db, "private")
    await set_app_setting(db, "price.private_action_cost", "12")
    await db.commit()

    # private 는 iOS 에서 빠지므로 앱은 안드로이드로 본다.
    item = (await _listed(client, ANDROID))[f"clip:{clip}"]
    assert item["credit_price"] == 12
    bought = await _buy_clip(client, clip, ANDROID, price=12, key="app-clip-1")
    assert bought.status_code == 200
    assert bought.json()["credit_price"] == 12
    assert bought.json()["balance"] == 38

    item = (await _listed(client, ANDROID))[f"clip:{clip}"]
    assert item["locked"] is False and item["owned"] is True and item["url"]


# ── 유료 숏츠는 웹에서 해외라도 돈을 받는다 ───────────────────────


async def test_web_shorts_are_paid_even_overseas_with_the_free_switch_on(client, db):
    product = await _catalog(db)
    await grant_credits(db, member_id=1, paid=100, bonus=0)
    await set_app_setting(db, "pricing.overseas_free", "true")
    await db.commit()

    listed = await client.get("/api/v1/shorts", headers={**_auth(1), **US, **WEB})
    item = listed.json()["shorts"][0]
    assert item["locked"] is True
    assert item["unlock_cost"] == 70

    packages = (await client.get("/api/v1/credits/packages", headers={**US, **WEB})).json()
    assert packages["free_access"] is False

    bought = await client.post(
        f"/api/v1/products/{product.id}/purchase",
        headers={**_auth(1), "Idempotency-Key": "web-us-buy-1", **US, **WEB},
        json={"expected_credit_price": 70, "expected_price_version": 1},
    )
    assert bought.status_code == 200
    assert bought.json()["spent_paid_credit"] == 70
    assert await _count(db, MemberProductPurchase) == 1


async def test_app_shorts_stay_free_overseas_with_the_switch_on(client, db):
    await _catalog(db)
    await set_app_setting(db, "pricing.overseas_free", "true")
    await db.commit()

    item = (await client.get("/api/v1/shorts", headers={**_auth(1), **US})).json()["shorts"][0]
    assert item["locked"] is False
    assert item["unlock_cost"] == 0


# ── "너에게만" ─────────────────────────────────────────────────────


async def test_web_exclusive_post_opens_by_purchase_without_girlfriend_stage(client, db):
    await _seed_exclusive(db, stage=0)
    await grant_credits(db, member_id=1, paid=100, bonus=0)
    await db.commit()

    bought = await client.post(
        "/api/v1/products/900/purchase",
        headers={**_auth(1), "Idempotency-Key": "web-exclusive-1", **WEB},
        json={"expected_credit_price": 30, "expected_price_version": 2},
    )
    assert bought.status_code == 200, bought.text
    assert bought.json()["spent_paid_credit"] == 30

    web = _post((await client.get("/api/v1/characters/1/gallery", headers={**_auth(1), **WEB})).json(), 60)
    assert web["locked"] is False
    assert len(web["media_urls"]) == 1

    # 앱은 그대로 두 문이다 — 샀어도 여자친구 전이면 잠겨 있다.
    app_item = _post((await client.get("/api/v1/characters/1/gallery", headers=_auth(1))).json(), 60)
    assert app_item["locked"] is True


async def test_web_exclusive_post_stays_locked_until_bought(client, db):
    await _seed_exclusive(db, stage=3)
    item = _post((await client.get("/api/v1/characters/1/gallery", headers={**_auth(1), **WEB})).json(), 60)
    assert item["locked"] is True
    assert item["unlock_cost"] == 30


# ── 통화 답장·글 채팅 (messages:stream) ───────────────────────────


class _PassedGuard(Exception):
    pass


@pytest.fixture
def stream_route(monkeypatch, db_session_factory):
    """스트림 라우트를 문(guard)까지만 돌린다. 문을 지나면 용량 획득에서 418 로 멈춘다."""
    monkeypatch.setattr(get_settings(), "chat_stream_enabled", True)
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", db_session_factory)

    async def passed(request):
        raise HTTPException(status_code=418, detail={"code": "PASSED_GUARD"})

    monkeypatch.setattr(conversation_stream, "_acquire_request_lease", passed)
    app.dependency_overrides[get_stream_member_id] = lambda: 1


async def _seed_pair(db, *, in_call: bool) -> int | None:
    db.add_all(
        [
            Character(id=7, name="한소민", handle="somin", chat_enabled=True, is_active=True),
            Member(id=1, status="active"),
        ]
    )
    pair = MemberCharacter(member_id=1, character_id=7)
    db.add(pair)
    await db.flush()
    call_id = None
    if in_call:
        call = VideoChatting(member_id=1, character_id=7, member_character_id=pair.id, status="active")
        db.add(call)
        await db.flush()
        call_id = call.id
    await db.commit()
    return call_id


async def _add_turns(db, *, call_id: int | None, n: int, **overrides) -> None:
    room = await get_or_create_room(db, member_id=1, character_id=7)
    await db.flush()
    fields = {"status": "completed", **overrides}
    for i in range(n):
        db.add(
            ChatStreamTurn(
                member_id=1, character_id=7, chatting_room_id=room.id,
                video_chatting_id=call_id, client_message_id=f"seed-{call_id}-{i}-{overrides}",
                user_message="", **fields,
            )
        )
    await db.commit()


async def _stream(client, headers: dict, client_message_id: str = "msg-new"):
    return await client.post(
        "/api/v1/conversations/somin/messages:stream",
        headers=headers,
        json={"message": "안녕", "client_message_id": client_message_id},
    )


async def test_web_text_chat_outside_a_call_is_blocked(client, db, stream_route):
    await _seed_pair(db, in_call=False)
    response = await _stream(client, WEB)
    assert response.status_code == 403
    assert response.json()["detail"] == {"code": "TEXT_CHAT_DISABLED"}


async def test_app_text_chat_outside_a_call_is_not_blocked(client, db, stream_route):
    await _seed_pair(db, in_call=False)
    assert (await _stream(client, {})).status_code == 418


async def test_web_call_replies_stop_at_the_daily_cap(client, db, stream_route):
    call_id = await _seed_pair(db, in_call=True)
    await set_app_setting(db, "web.daily_call_replies", "2")
    await db.commit()
    await _add_turns(db, call_id=call_id, n=1)
    # 세지 않는 것들: 실패한 턴, 오프닝, 통화 밖 턴.
    await _add_turns(db, call_id=call_id, n=1, status="failed")
    await _add_turns(db, call_id=call_id, n=1, operation_kind="opening")
    await _add_turns(db, call_id=None, n=1)

    assert (await _stream(client, WEB)).status_code == 418

    await _add_turns(db, call_id=call_id, n=1, chat_svc_run_id="run-2")
    blocked = await _stream(client, WEB)
    assert blocked.status_code == 429
    assert blocked.json()["detail"] == {"code": "DAILY_REPLY_LIMIT_REACHED", "limit": 2, "used": 2}

    # 이미 센 턴의 재시도(같은 client_message_id)는 막지 않는다.
    retry_id = (await db.scalar(
        select(ChatStreamTurn.client_message_id).where(
            ChatStreamTurn.chat_svc_run_id == "run-2"
        )
    ))
    assert (await _stream(client, WEB, retry_id)).status_code == 418

    # 앱은 상한이 없다.
    assert (await _stream(client, {})).status_code == 418


# ── 통화 답장·글 채팅 (옛 /messages) ──────────────────────────────


async def test_legacy_web_text_chat_outside_a_call_is_blocked(client, db, delegate_chat):
    delegate_chat(["안녕"])
    await _seed_pair(db, in_call=False)

    web = await client.post(
        "/api/v1/conversations/somin/messages", headers={**_auth(1), **WEB}, json={"message": "뭐해?"}
    )
    assert web.status_code == 403
    assert web.json()["detail"] == {"code": "TEXT_CHAT_DISABLED"}

    app_response = await client.post(
        "/api/v1/conversations/somin/messages", headers=_auth(1), json={"message": "뭐해?"}
    )
    assert app_response.status_code == 201, app_response.text


async def test_legacy_web_call_turn_stops_at_the_daily_cap(client, db, delegate_chat):
    delegate_chat(["안녕"])
    call_id = await _seed_pair(db, in_call=True)
    await set_app_setting(db, "web.daily_call_replies", "1")
    await db.commit()
    await _add_turns(db, call_id=call_id, n=1)

    blocked = await client.post(
        "/api/v1/conversations/somin/messages", headers={**_auth(1), **WEB}, json={"message": "뭐해?"}
    )
    assert blocked.status_code == 429
    assert blocked.json()["detail"] == {"code": "DAILY_REPLY_LIMIT_REACHED", "limit": 1, "used": 1}
