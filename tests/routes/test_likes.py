from app.models.character.character import Character
from app.models.character.character_profile_card import CharacterProfileCard
from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_like import GalleryLike
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.member.member import Member
from app.models.shorts.shorts import Shorts
from app.models.shorts.shorts_like import ShortsLike
from app.services.auth import create_access_token


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _seed_base(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, name="Vivian"))
    await db.flush()


async def test_liked_shorts_latest_first_with_thumb_fallback(client, db):
    await _seed_base(db)
    # 미디어 1 은 thumb 이 있고, 미디어 2 는 원본만 있다.
    db.add(Media(id=1, media_type="video"))
    db.add(Media(id=2, media_type="video"))
    db.add(FileStore(media_id=1, variant_type="thumb", key="shorts/1/thumb.jpg", size_byte=1))
    db.add(FileStore(media_id=1, variant_type="original", key="shorts/1/original.mp4", size_byte=1))
    db.add(FileStore(media_id=2, variant_type="original", key="shorts/2/original.mp4", size_byte=1))
    db.add(Shorts(id=100, character_id=1, media_id=1, caption="첫 번째"))
    db.add(Shorts(id=200, character_id=1, media_id=2, caption="두 번째"))
    db.add(ShortsLike(id=1, member_id=1, shorts_id=100))
    db.add(ShortsLike(id=2, member_id=1, shorts_id=200))
    await db.flush()

    r = await client.get("/api/v1/members/me/likes/shorts", headers=_auth(1))
    assert r.status_code == 200
    items = r.json()["items"]
    # 좋아요 최신순
    assert [i["id"] for i in items] == [200, 100]
    assert items[0]["character_name"] == "Vivian"
    # thumb 이 있으면 thumb, 없으면 원본으로 폴백
    assert items[1]["thumb_url"].endswith("shorts/1/thumb.jpg")
    assert items[0]["thumb_url"].endswith("shorts/2/original.mp4")


async def test_liked_shorts_uses_account_language(client, db):
    await _seed_base(db)
    member = await db.get(Member, 1)
    member.preferred_locale = "hi-IN"
    db.add(CharacterProfileCard(character_id=1, locale="hi", name="विवियन"))
    db.add(Media(id=1, media_type="video"))
    db.add(Shorts(id=1, character_id=1, media_id=1))
    db.add(ShortsLike(id=1, member_id=1, shorts_id=1))
    await db.flush()

    response = await client.get("/api/v1/members/me/likes/shorts", headers=_auth(1))
    assert response.json()["items"][0]["character_name"] == "विवियन"


async def test_liked_shorts_requires_auth(client, db):
    await _seed_base(db)
    r = await client.get("/api/v1/members/me/likes/shorts")
    assert r.status_code == 401


async def _seed_gallery(db):
    """게시글 1개에 이미지(thumb+large+original)와 영상(thumb+original)을 담는다."""
    db.add(Media(id=1, media_type="image"))
    db.add(Media(id=2, media_type="video"))
    db.add(FileStore(media_id=1, variant_type="thumb", key="g/1/thumb.jpg", size_byte=1))
    db.add(FileStore(media_id=1, variant_type="large", key="g/1/large.jpg", size_byte=1))
    db.add(FileStore(media_id=1, variant_type="original", key="g/1/original.jpg", size_byte=1))
    db.add(FileStore(media_id=2, variant_type="thumb", key="g/2/thumb.jpg", size_byte=1))
    db.add(FileStore(media_id=2, variant_type="original", key="g/2/original.mp4", size_byte=1))
    db.add(Gallery(id=50, character_id=1, caption="오늘의 나"))
    db.add(GalleryMedia(id=1, gallery_id=50, media_id=1, content_order=0))
    db.add(GalleryMedia(id=2, gallery_id=50, media_id=2, content_order=1))
    db.add(GalleryLike(id=1, member_id=1, gallery_id=50))
    await db.flush()


async def test_liked_gallery_flattens_media_and_ranks_variants(client, db):
    await _seed_base(db)
    await _seed_gallery(db)

    r = await client.get("/api/v1/members/me/likes/gallery", headers=_auth(1))
    assert r.status_code == 200
    items = r.json()["items"]
    # 게시글 1개가 미디어 단위로 펴진다 (content_order 순)
    assert len(items) == 2
    image, video = items
    assert image["gallery_id"] == 50 and image["is_video"] is False
    # 크게 볼 URL 은 large > original
    assert image["url"].endswith("g/1/large.jpg")
    assert image["thumb_url"].endswith("g/1/thumb.jpg")
    # 영상은 목록에서 정지컷(thumb), 크게 볼 때는 원본
    assert video["is_video"] is True
    assert video["thumb_url"].endswith("g/2/thumb.jpg")
    assert video["url"].endswith("g/2/original.mp4")


async def test_liked_gallery_limit_counts_media_not_galleries(client, db):
    await _seed_base(db)
    db.add(Gallery(id=50, character_id=1))
    for mid in (1, 2, 3):
        db.add(Media(id=mid, media_type="image"))
        db.add(FileStore(media_id=mid, variant_type="original", key=f"g/{mid}/o.jpg", size_byte=1))
        db.add(GalleryMedia(id=mid, gallery_id=50, media_id=mid, content_order=mid))
    db.add(GalleryLike(id=1, member_id=1, gallery_id=50))
    await db.flush()

    r = await client.get("/api/v1/members/me/likes/gallery?limit=2", headers=_auth(1))
    assert len(r.json()["items"]) == 2


async def test_liked_gallery_requires_auth(client, db):
    await _seed_base(db)
    r = await client.get("/api/v1/members/me/likes/gallery")
    assert r.status_code == 401
