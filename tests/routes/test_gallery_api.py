from app.models.character.character import Character
from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_like import GalleryLike
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.media import Media
from app.models.member.member import Member
from app.services.auth import create_access_token


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _seed(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, name="Vivian"))
    db.add(Media(id=1, media_type="image"))
    db.add(Media(id=2, media_type="image"))
    db.add(Gallery(id=50, character_id=1, caption="오늘의 나"))
    db.add(GalleryMedia(id=1, gallery_id=50, media_id=1, content_order=0))
    db.add(GalleryMedia(id=2, gallery_id=50, media_id=2, content_order=1))
    await db.flush()


async def test_gallery_lists_posts_with_photos(client, db):
    await _seed(db)
    r = await client.get("/api/v1/characters/1/gallery")
    assert r.status_code == 200
    item = r.json()["items"][0]
    assert item["id"] == 50
    assert item["caption"] == "오늘의 나"
    assert item["media_ids"] == [1, 2]  # content_order 순
    assert item["liked"] is False
    assert item["like_count"] == 0
    assert item["is_paid"] is False
    assert item["unlock_cost"] is None


async def test_paid_gallery_exposes_lock_metadata_without_hiding_photos(client, db):
    await _seed(db)
    row = await db.get(Gallery, 50)
    row.access_tier = "paid"
    row.unlock_cost = 50
    await db.flush()

    item = (await client.get("/api/v1/characters/1/gallery")).json()["items"][0]
    assert item["is_paid"] is True
    assert item["unlock_cost"] == 50
    assert item["media_ids"] == [1, 2]


async def test_gallery_like_flow(client, db):
    await _seed(db)
    r = await client.post("/api/v1/gallery/50/like", headers=_auth(1))
    assert r.json() == {"liked": True, "like_count": 1}
    item = (await client.get("/api/v1/characters/1/gallery", headers=_auth(1))).json()["items"][0]
    assert item["liked"] is True and item["like_count"] == 1
    r2 = await client.delete("/api/v1/gallery/50/like", headers=_auth(1))
    assert r2.json() == {"liked": False, "like_count": 0}


async def test_gallery_like_idempotent(client, db):
    await _seed(db)
    await client.post("/api/v1/gallery/50/like", headers=_auth(1))
    r2 = await client.post("/api/v1/gallery/50/like", headers=_auth(1))
    assert r2.status_code == 200
    assert r2.json() == {"liked": True, "like_count": 1}


async def test_gallery_like_missing_404(client, db):
    db.add(Member(id=1, status="active"))
    await db.flush()
    r = await client.post("/api/v1/gallery/999/like", headers=_auth(1))
    assert r.status_code == 404
