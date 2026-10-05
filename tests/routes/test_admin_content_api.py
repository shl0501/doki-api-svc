"""운영 API — 유료 콘텐츠·앱 설정을 앱 수정 없이 바꾼다."""

import pytest

from app.config import get_settings
from app.models.character.character import Character
from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.member.member import Member
from app.models.shorts.shorts import Shorts
from app.services.auth import create_access_token
from app.services.credit.ledger import grant_credits

ADMIN_TOKEN = "admin-content-test-token-0123456789"
ADMIN = {"X-Admin-Token": ADMIN_TOKEN}


@pytest.fixture(autouse=True)
def admin_token(monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_token", ADMIN_TOKEN, raising=False)


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _seed(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, name="Vivian", is_active=True))
    db.add(Media(id=7, media_type="video"))
    db.add(FileStore(media_id=7, variant_type="original", key="c/1/g/v7/original.mp4", size_byte=1))
    db.add(FileStore(media_id=7, variant_type="thumb", key="c/1/g/v7/original_thumb.jpg", size_byte=1))
    db.add(FileStore(media_id=7, variant_type="thumb_blur", key="c/1/g/v7/thumb_blur.jpg", size_byte=1))
    db.add(Shorts(id=10, character_id=1, media_id=7, caption="산책"))
    db.add(Gallery(id=60, character_id=1, caption="산책"))
    db.add(GalleryMedia(id=7, gallery_id=60, media_id=7, content_order=0))
    await db.flush()


async def _short(client, headers=None):
    body = (await client.get("/api/v1/shorts", headers=headers or {})).json()["shorts"]
    return next((s for s in body if s["id"] == 10), None)


async def test_token_is_required(client, db):
    await _seed(db)
    assert (await client.get("/api/v1/admin/content/shorts")).status_code == 401
    r = await client.get("/api/v1/admin/content/shorts", headers={"X-Admin-Token": "nope"})
    assert r.status_code == 401


async def test_making_a_short_paid_locks_it_everywhere_without_a_client_change(client, db):
    await _seed(db)
    r = await client.patch("/api/v1/admin/content/shorts/10", json={"is_paid": True, "credit_price": 40}, headers=ADMIN)
    assert r.status_code == 200, r.text
    admin = r.json()
    assert admin["is_paid"] and admin["credit_price"] == 40 and admin["price_version"] == 1
    assert admin["gallery_ids"] == [60]

    item = await _short(client, _auth(1))
    assert item["locked"] is True and item["product_id"] == admin["product_id"]
    assert item["unlock_cost"] == 40 and item["video_url"] is None
    assert "thumb_blur" in item["thumbnail_url"]


async def test_price_change_bumps_the_version_so_stale_purchases_fail(client, db):
    await _seed(db)
    await grant_credits(db, member_id=1, paid=100, bonus=0)
    await db.flush()
    first = (await client.patch("/api/v1/admin/content/shorts/10", json={"is_paid": True, "credit_price": 40}, headers=ADMIN)).json()
    second = (await client.patch("/api/v1/admin/content/shorts/10", json={"credit_price": 55}, headers=ADMIN)).json()
    assert second["product_id"] == first["product_id"]
    assert second["credit_price"] == 55 and second["price_version"] == 2

    stale = await client.post(
        f"/api/v1/products/{first['product_id']}/purchase",
        json={"expected_credit_price": 40, "expected_price_version": 1},
        headers=_auth(1) | {"Idempotency-Key": "stale-key-0001"},
    )
    assert stale.status_code == 409
    fresh = await client.post(
        f"/api/v1/products/{first['product_id']}/purchase",
        json={"expected_credit_price": 55, "expected_price_version": 2},
        headers=_auth(1) | {"Idempotency-Key": "fresh-key-0001"},
    )
    assert fresh.status_code == 200, fresh.text
    item = await _short(client, _auth(1))
    assert item["locked"] is False and item["video_url"]


async def test_making_it_free_again_stops_selling(client, db):
    await _seed(db)
    await client.patch("/api/v1/admin/content/shorts/10", json={"is_paid": True, "credit_price": 40}, headers=ADMIN)
    r = (await client.patch("/api/v1/admin/content/shorts/10", json={"is_paid": False}, headers=ADMIN)).json()
    assert r["is_paid"] is False and r["product_id"] is None
    item = await _short(client)
    assert item["locked"] is False and item["video_url"]


async def test_paid_without_a_price_is_refused(client, db):
    await _seed(db)
    r = await client.patch("/api/v1/admin/content/shorts/10", json={"is_paid": True}, headers=ADMIN)
    assert r.status_code == 422


async def test_hiding_a_short_hides_its_post_too_and_can_be_undone(client, db):
    await _seed(db)
    r = await client.delete("/api/v1/admin/content/shorts/10", headers=ADMIN)
    assert r.status_code == 200 and r.json()["is_active"] is False
    assert await _short(client) is None
    posts = (await client.get("/api/v1/characters/1/gallery")).json()["items"]
    assert all(p["id"] != 60 for p in posts), "숏츠를 내렸는데 같은 콘텐츠의 게시글이 남았다"

    await client.patch("/api/v1/admin/content/shorts/10", json={"is_active": True}, headers=ADMIN)
    assert await _short(client) is not None


async def test_rating_change_applies_to_the_post_too(client, db):
    await _seed(db)
    await client.patch("/api/v1/admin/content/shorts/10", json={"audience_rating": "ADULT"}, headers=ADMIN)
    assert (await db.get(Gallery, 60)).audience_rating == "ADULT"


async def test_config_values_are_validated_and_published(client, db):
    bad = await client.put("/api/v1/admin/content/config/game.call_turn_limit", json={"value": "zero"}, headers=ADMIN)
    assert bad.status_code == 422
    ok = await client.put("/api/v1/admin/content/config/game.call_turn_limit", json={"value": "12"}, headers=ADMIN)
    assert ok.status_code == 200
    assert (await client.get("/api/v1/app/config")).json()["game.call_turn_limit"] == "12"
