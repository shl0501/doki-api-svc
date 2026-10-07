"""해외 접속자 무료(`pricing.overseas_free`).

해외(KR 아님) 접속자는 크레딧이 드는 모든 것을 무료로 쓴다. 보려는 것:

- KR(헤더 없음)은 그대로 차감되고 잠긴다.
- 해외(CloudFront 비밀 헤더가 맞고 국가가 US)는 차감 없이 열린다. 구매·소장·해금 기록을
  남기지 않는다 — 스위치를 끄면 다시 잠겨야 한다.
- 비밀 헤더가 틀리면 US 헤더가 있어도 KR 로 본다(위조로 무료가 되지 않는다).
- 스위치가 false 면 해외도 유료다.
- 웹(`X-Client-Platform: web`)은 이 스위치를 타지 않는다(`test_web_free.py`).
"""

import pytest
from sqlalchemy import func, select

from app.config import get_settings
from app.models.character.character_photo import CharacterPhoto, PhotoAccessTier, PhotoStatus
from app.models.credit.credit_package import CreditPackage
from app.models.credit.product import MemberProductPurchase, MemberShortsEntitlement
from app.models.credit.special_clip_entitlement import MemberSpecialClipEntitlement
from app.models.member.member_photo_unlock import MemberPhotoUnlock
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.services.credit import get_balance
from app.services.credit.ledger import grant_credits
from tests.app_settings_seed import set_app_setting
from tests.routes.test_product_purchase_api import _auth, _catalog
from tests.routes.test_public_character_assets import _seed_clip

ORIGIN_SECRET = "origin-secret-for-tests"
KEY = "pricing.overseas_free"


@pytest.fixture(autouse=True)
def origin_secret(monkeypatch):
    monkeypatch.setattr(get_settings(), "cloudfront_origin_secret", ORIGIN_SECRET)


@pytest.fixture(autouse=True)
async def overseas_free_on(db):
    # 스위트 시드는 이 스위치를 끈다(해외 PayPal 테스트용). 여기서는 운영 기본값(true)으로 켠다.
    await set_app_setting(db, KEY, "true")
    await db.commit()


US = {"CloudFront-Viewer-Country": "US", "X-Origin-Verify": ORIGIN_SECRET}
FORGED = {"CloudFront-Viewer-Country": "US", "X-Origin-Verify": "wrong-secret"}


async def _count(db, model) -> int:
    return await db.scalar(select(func.count()).select_from(model))


# ── 상품(유료 숏츠) ───────────────────────────────────────────────


async def _buy(client, product_id: int, headers: dict, key: str = "buy-free-10"):
    return await client.post(
        f"/api/v1/products/{product_id}/purchase",
        headers={**_auth(1), "Idempotency-Key": key, **headers},
        json={"expected_credit_price": 70, "expected_price_version": 1},
    )


async def test_overseas_product_is_free_and_leaves_no_purchase(client, db):
    product = await _catalog(db)
    await grant_credits(db, member_id=1, paid=100, bonus=0)
    await db.commit()

    listed = await client.get("/api/v1/shorts", headers={**_auth(1), **US})
    item = listed.json()["shorts"][0]
    assert item["locked"] is False
    assert item["unlocked"] is True
    assert item["unlock_cost"] == 0
    assert item["video_url"]

    bought = await _buy(client, product.id, US)
    assert bought.status_code == 200
    body = bought.json()
    assert body["purchase_id"] == 0
    assert body["status"] == "free"
    assert body["spent_paid_credit"] == 0 and body["spent_free_credit"] == 0
    assert body["unlocked_shorts_ids"] == [10]
    assert (await get_balance(db, 1))[0] == 100
    assert await _count(db, MemberProductPurchase) == 0
    assert await _count(db, MemberShortsEntitlement) == 0


@pytest.mark.parametrize("headers", [{}, FORGED], ids=["kr", "forged-secret"])
async def test_domestic_or_forged_viewer_still_pays(client, db, headers):
    product = await _catalog(db)
    await grant_credits(db, member_id=1, paid=100, bonus=0)
    await db.commit()

    listed = await client.get("/api/v1/shorts", headers={**_auth(1), **headers})
    item = listed.json()["shorts"][0]
    assert item["locked"] is True
    assert item["unlock_cost"] == 70
    assert item["video_url"] is None

    bought = await _buy(client, product.id, headers)
    assert bought.status_code == 200
    assert bought.json()["purchase_id"] > 0
    assert bought.json()["spent_paid_credit"] == 70
    assert await _count(db, MemberProductPurchase) == 1


async def test_switch_off_makes_overseas_pay_and_relocks(client, db):
    product = await _catalog(db)
    await grant_credits(db, member_id=1, paid=100, bonus=0)
    await db.commit()
    assert (await _buy(client, product.id, US, key="free-first")).json()["status"] == "free"

    await set_app_setting(db, KEY, "false")
    await db.commit()

    listed = await client.get("/api/v1/shorts", headers={**_auth(1), **US})
    assert listed.json()["shorts"][0]["locked"] is True  # 무료 기간에 연 것은 남지 않는다

    bought = await _buy(client, product.id, US, key="paid-after")
    assert bought.json()["spent_paid_credit"] == 70
    assert (await get_balance(db, 1))[0] == 30


# ── 채팅 사진 ─────────────────────────────────────────────────────


async def _paid_photo(db) -> tuple[int, int]:
    from app.models.character.character import Character
    from app.models.member.member import Member

    db.add_all([Character(id=7, name="한소민", chat_enabled=True, is_active=True), Member(id=1, status="active")])
    media = Media(media_type="image", status="ready")
    db.add(media)
    await db.flush()
    db.add(FileStore(media_id=media.id, variant_type="original", key="photo/original.png", size_byte=1))
    photo = CharacterPhoto(
        character_id=7, media_id=media.id, photo_key="after_shower", scenario="home",
        access_tier=PhotoAccessTier.PAID, unlock_cost=30, status=PhotoStatus.LIVE,
    )
    db.add(photo)
    await db.flush()
    await grant_credits(db, member_id=1, paid=100, bonus=0)
    await db.commit()
    return 7, photo.id


async def test_overseas_photo_is_open_and_unlock_spends_nothing(client, db):
    character_id, photo_id = await _paid_photo(db)

    listed = await client.get(f"/api/v1/characters/{character_id}/photos", headers={**_auth(1), **US})
    photo = listed.json()["photos"][0]
    assert photo["locked"] is False
    assert photo["unlock_cost"] == 0
    assert photo["url"]

    unlocked = await client.post(
        f"/api/v1/characters/{character_id}/photos/{photo_id}/unlock",
        headers={**_auth(1), "Idempotency-Key": "photo-free-1", **US},
        json={"expected_credit_price": 30},
    )
    assert unlocked.status_code == 200
    assert unlocked.json()["spent_credit"] == 0
    assert unlocked.json()["url"]
    assert (await get_balance(db, 1))[0] == 100
    assert await _count(db, MemberPhotoUnlock) == 0


async def test_domestic_photo_stays_locked_and_paid(client, db):
    character_id, photo_id = await _paid_photo(db)

    listed = await client.get(f"/api/v1/characters/{character_id}/photos", headers=_auth(1))
    assert listed.json()["photos"][0]["locked"] is True
    assert listed.json()["photos"][0]["unlock_cost"] == 30

    unlocked = await client.post(
        f"/api/v1/characters/{character_id}/photos/{photo_id}/unlock",
        headers={**_auth(1), "Idempotency-Key": "photo-kr-1"},
        json={"expected_credit_price": 30},
    )
    assert unlocked.json()["spent_credit"] == 30
    assert await _count(db, MemberPhotoUnlock) == 1


# ── 특별행동 ──────────────────────────────────────────────────────


async def _paid_clip(db):
    from app.models.character.character import Character
    from app.models.member.member import Member

    db.add(Character(id=92, name="Minji", is_active=False))
    await db.flush()
    clip = await _seed_clip(
        db, 92, "paid_aegyo", play_type="action", label="유료 애교", title="유료 애교",
        status="live", access_tier="paid", audience_rating="ALL", action_category="aegyo",
    )
    db.add(Member(id=1, status="active"))
    await db.flush()
    await grant_credits(db, member_id=1, paid=0, bonus=10)
    await db.commit()
    return clip


async def test_overseas_special_clip_is_open_and_purchase_spends_nothing(client, db):
    clip = await _paid_clip(db)

    # 해외 무료는 앱에만 남는다(웹은 `web_free` 규칙). 앱 목록에도 오르는 애교 클립으로 본다.
    listed = await client.get(
        "/api/v1/characters/92/special-clips?stage=1", headers={**_auth(1), **US}
    )
    item = next(a for a in listed.json()["actions"] if a["asset_ref"] == f"clip:{clip.id}")
    assert item["locked"] is False
    assert item["owned"] is True
    assert item["credit_price"] == 0
    assert item["url"]

    bought = await client.post(
        f"/api/v1/characters/92/special-clips/clip:{clip.id}/purchase",
        headers={**_auth(1), "Idempotency-Key": "clip-free-1", **US},
        json={"expected_credit_price": 10},
    )
    assert bought.status_code == 200
    assert bought.json()["entitlement_id"] == 0
    assert bought.json()["spent_free_credit"] == 0
    assert bought.json()["balance"] == 10
    assert await _count(db, MemberSpecialClipEntitlement) == 0


async def test_domestic_special_clip_stays_locked(client, db):
    clip = await _paid_clip(db)

    listed = await client.get(
        "/api/v1/characters/92/special-clips?stage=1", headers={**_auth(1), **FORGED}
    )
    item = next(a for a in listed.json()["actions"] if a["asset_ref"] == f"clip:{clip.id}")
    assert item["locked"] is True
    assert item["lock_reason"] == "purchase_required"
    assert item["credit_price"] == 10
    assert item["url"] is None


# ── 충전 상품 목록 ────────────────────────────────────────────────


async def _packages(db):
    db.add(CreditPackage(id=5, paid_credit=100, bonus_credit=10, price=1000))
    await db.commit()


async def test_packages_tell_overseas_web_and_app_it_is_free(client, db):
    await _packages(db)

    web = (await client.get("/api/v1/credits/packages", headers=US)).json()
    assert web["free_access"] is True
    assert web["payment_available"] is False

    app = (
        await client.get("/api/v1/credits/packages", headers={**US, "X-Client-Platform": "ios"})
    ).json()
    assert app["free_access"] is True
    assert app["payment_available"] is False


@pytest.mark.parametrize("headers", [{}, FORGED], ids=["kr", "forged-secret"])
async def test_packages_are_not_free_for_domestic_viewers(client, db, headers):
    await _packages(db)

    web = (await client.get("/api/v1/credits/packages", headers=headers)).json()
    assert web["free_access"] is False
    app = (
        await client.get(
            "/api/v1/credits/packages", headers={**headers, "X-Client-Platform": "ios"}
        )
    ).json()
    assert app["free_access"] is False


async def test_packages_are_not_free_when_switch_is_off(client, db):
    await _packages(db)
    await set_app_setting(db, KEY, "false")
    await db.commit()

    web = (await client.get("/api/v1/credits/packages", headers=US)).json()
    assert web["free_access"] is False
