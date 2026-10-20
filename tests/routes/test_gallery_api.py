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


async def test_gallery_caption_follows_requested_locale(client, db):
    await _seed(db)
    gallery = await db.get(Gallery, 50)
    gallery.caption = "창가에서"
    await db.flush()

    hindi = (await client.get("/api/v1/characters/1/gallery", params={"locale": "hi"})).json()["items"][0]
    assert hindi["caption"] == "खिड़की के पास"
    assert (await client.get("/api/v1/characters/1/gallery")).json()["items"][0]["caption"] == "창가에서"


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


# ---------------- "너에게만" — 짝 숏츠가 유료인 글 ----------------


async def _seed_exclusive(db, *, stage=0, entitled=False):
    """게시글 60 과 숏츠 10 이 같은 영상(미디어 7)이고, 숏츠가 유료(30 크레딧)다."""
    from app.models.credit.product import Product, ProductShorts
    from app.models.media.file_store import FileStore
    from app.services.credit.commerce import purchase_product
    from app.services.credit.ledger import grant_credits
    from app.models.member.member_character import MemberCharacter
    from app.models.shorts.shorts import Shorts

    await _seed(db)
    db.add(Media(id=7, media_type="video"))
    db.add(FileStore(media_id=7, variant_type="original", key="c/1/gallery/v7/original.mp4", size_byte=1))
    db.add(FileStore(media_id=7, variant_type="thumb", key="c/1/gallery/v7/original_thumb.jpg", size_byte=1))
    db.add(FileStore(media_id=7, variant_type="thumb_blur", key="c/1/gallery/v7/thumb_blur.jpg", size_byte=1))
    db.add(Gallery(id=60, character_id=1, caption="너만 봐"))
    db.add(GalleryMedia(id=7, gallery_id=60, media_id=7, content_order=0))
    db.add(Shorts(id=10, character_id=1, media_id=7, caption="너만 봐", access_tier="paid"))
    product = Product(
        id=900, code="shorts-10", product_type="shorts", name="너만 봐",
        credit_price=30, price_version=2, is_active=True,
    )
    db.add(product)
    await db.flush()
    db.add(ProductShorts(product_id=900, shorts_id=10, is_primary_offer=True))
    if stage:
        db.add(MemberCharacter(member_id=1, character_id=1, cleared_stage_count=stage))
    if entitled:
        # 지어낸 행이 아니라 실제 구매 경로로 권한을 만든다 — 숏츠에서 산 것과 같은 기록이다.
        await grant_credits(db, member_id=1, paid=100, bonus=0)
        await purchase_product(
            db, member_id=1, product_id=900, idempotency_key="k-12345678",
            expected_credit_price=30, expected_price_version=2,
        )
    await db.flush()


def _post(body, gallery_id):
    return next(item for item in body["items"] if item["id"] == gallery_id)


async def test_post_whose_short_is_paid_goes_to_the_exclusive_tab(client, db):
    await _seed_exclusive(db)
    body = (await client.get("/api/v1/characters/1/gallery", headers=_auth(1))).json()

    exclusive = _post(body, 60)
    assert exclusive["visibility"] == "girlfriend"
    assert exclusive["is_paid"] is True
    assert (exclusive["shorts_id"], exclusive["product_id"], exclusive["price_version"]) == (10, 900, 2)
    assert exclusive["unlock_cost"] == 30
    # 숏츠가 무료인 글은 그대로 공개 탭이다.
    assert _post(body, 50)["visibility"] == "public"
    assert _post(body, 50)["locked"] is False


async def test_before_becoming_a_girlfriend_only_the_blurred_preview_is_shown(client, db):
    """탭이 닫힌 사람에게도 무엇이 기다리는지는 보인다 — 흐린 사본만. 원본·선명한 축소본은 안 준다."""
    await _seed_exclusive(db, stage=2, entitled=True)
    item = _post((await client.get("/api/v1/characters/1/gallery", headers=_auth(1))).json(), 60)

    assert item["locked"] is True, "샀더라도 여자친구가 되기 전에는 게시글 탭에서 열리지 않는다"
    assert item["media_urls"] == []
    assert len(item["thumb_urls"]) == 1, "여자친구 전에도 무엇이 있는지는 보여야 한다"
    assert "thumb_blur" in item["thumb_urls"][0], "여자친구 전인데 원본 썸네일이 나갔다"
    assert item["visibility"] == "girlfriend"
    assert item["unlock_cost"] == 30


async def test_before_becoming_a_girlfriend_no_preview_without_a_blurred_copy(client, db):
    """흐린 사본이 아직 없으면 아무것도 안 준다 — 원본 썸네일로 떨어지면 안 된다."""
    from sqlalchemy import delete
    from app.models.media.file_store import FileStore

    await _seed_exclusive(db, stage=1)
    await db.execute(delete(FileStore).where(FileStore.variant_type == "thumb_blur"))
    await db.flush()
    item = _post((await client.get("/api/v1/characters/1/gallery", headers=_auth(1))).json(), 60)

    assert item["locked"] is True
    assert item["media_urls"] == [] and item["thumb_urls"] == []


async def test_a_girlfriend_who_has_not_bought_sees_the_preview_and_the_price(client, db):
    await _seed_exclusive(db, stage=3)
    item = _post((await client.get("/api/v1/characters/1/gallery", headers=_auth(1))).json(), 60)

    assert item["locked"] is True
    assert item["media_urls"] == [], "안 산 글의 원본 주소가 나갔다"
    assert len(item["thumb_urls"]) == 1, "무엇을 사는지는 보여야 한다"
    # 미리보기는 흐린 사본이다 — 원본 썸네일을 주면 사지 않고도 볼 수 있다.
    assert "thumb_blur" in item["thumb_urls"][0], "안 산 글의 원본 썸네일이 나갔다"
    assert item["unlock_cost"] == 30


async def test_a_girlfriend_who_bought_the_short_sees_the_post(client, db):
    """숏츠에서 산 것이 게시글에서도 열린다 — 같은 콘텐츠라 한 번만 산다."""
    await _seed_exclusive(db, stage=3, entitled=True)
    item = _post((await client.get("/api/v1/characters/1/gallery", headers=_auth(1))).json(), 60)

    assert item["locked"] is False
    assert len(item["media_urls"]) == 1
    assert item["visibility"] == "girlfriend"


async def test_bought_video_uses_original_even_when_large_preview_exists(client, db):
    from app.models.media.file_store import FileStore

    await _seed_exclusive(db, stage=3, entitled=True)
    db.add(FileStore(media_id=7, variant_type="large", key="c/1/gallery/v7/large.jpg", size_byte=1))
    await db.flush()

    item = _post((await client.get("/api/v1/characters/1/gallery", headers=_auth(1))).json(), 60)
    assert item["media_types"] == ["video"]
    assert "original.mp4" in item["media_urls"][0]


async def test_exclusive_post_stays_locked_for_guests(client, db):
    await _seed_exclusive(db)
    item = _post((await client.get("/api/v1/characters/1/gallery")).json(), 60)

    assert item["locked"] is True
    assert item["media_urls"] == []
    assert all("thumb_blur" in u for u in item["thumb_urls"]), "게스트에게 원본 썸네일이 나갔다"
    assert len(item["thumb_urls"]) == 1


async def test_unbought_paid_short_shows_only_the_blurred_preview(client, db):
    """숏츠 목록도 같은 문이다 — 안 산 유료 편은 흐린 사본만, 사면 원본 썸네일."""
    await _seed_exclusive(db, stage=3)
    # 숏츠 목록은 활성 캐릭터만 싣는다.
    (await db.get(Character, 1)).is_active = True
    await db.flush()
    item = next(s for s in (await client.get("/api/v1/shorts", headers=_auth(1))).json()["shorts"] if s["id"] == 10)
    assert item["locked"] is True
    assert item["video_url"] is None
    assert "thumb_blur" in item["thumbnail_url"], "안 산 숏츠의 원본 썸네일이 나갔다"


async def test_bought_paid_short_shows_the_original_preview(client, db):
    await _seed_exclusive(db, stage=3, entitled=True)
    # 숏츠 목록은 활성 캐릭터만 싣는다.
    (await db.get(Character, 1)).is_active = True
    await db.flush()
    item = next(s for s in (await client.get("/api/v1/shorts", headers=_auth(1))).json()["shorts"] if s["id"] == 10)
    assert item["video_url"]
    assert "original_thumb" in item["thumbnail_url"]


async def test_liking_a_locked_post_does_not_open_it_in_my_tab(client, db):
    """좋아요는 잠긴 글에도 누를 수 있다. MY 탭이 구매를 건너뛰는 문이 되면 안 된다."""
    from app.models.gallery.gallery_like import GalleryLike
    from app.models.shorts.shorts_like import ShortsLike

    await _seed_exclusive(db, stage=3)
    db.add(GalleryLike(member_id=1, gallery_id=60))
    db.add(ShortsLike(member_id=1, shorts_id=10))
    await db.flush()

    gallery = (await client.get("/api/v1/members/me/likes/gallery", headers=_auth(1))).json()["items"]
    shorts = (await client.get("/api/v1/members/me/likes/shorts", headers=_auth(1))).json()["items"]
    post = next(i for i in gallery if i["gallery_id"] == 60)
    assert post["url"] is None, "안 산 글의 원본 주소가 MY 탭으로 나갔다"
    assert "thumb_blur" in post["thumb_url"]
    assert "thumb_blur" in next(i for i in shorts if i["id"] == 10)["thumb_url"]


async def test_liked_post_opens_after_buying(client, db):
    from app.models.gallery.gallery_like import GalleryLike

    await _seed_exclusive(db, stage=3, entitled=True)
    db.add(GalleryLike(member_id=1, gallery_id=60))
    await db.flush()
    post = next(
        i for i in (await client.get("/api/v1/members/me/likes/gallery", headers=_auth(1))).json()["items"]
        if i["gallery_id"] == 60
    )
    assert post["url"] and "original" in post["url"]
