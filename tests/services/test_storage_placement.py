"""적재 도구의 공통 절차 — 원천 이름으로 찾고, 없을 때만 새 자산에 올린다."""

import pytest

from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.services.storage import keys, placement, s3


@pytest.fixture
def uploads(monkeypatch):
    put: dict[str, tuple[bytes, str]] = {}
    monkeypatch.setattr(
        s3, "put_bytes",
        lambda _client, *, key, content, content_type: put.__setitem__(key, (content, content_type)),
    )
    return put


def test_files_of_one_media_share_one_random_asset(tmp_path, uploads):
    video = tmp_path / "anything.mp4"
    video.write_bytes(b"video")
    files = [
        placement.SourceFile("original", "mp4", "old/original.mp4", "video/mp4", video),
        placement.SourceFile("thumb", ".JPG", "old/thumb.jpg", "image/jpeg", b"jpg"),
    ]

    rows = placement.upload_asset(8, "content_media", files, s3_client=None)

    assert [(r["variant_type"], r["source_ref"], r["size_byte"]) for r in rows] == [
        ("original", "old/original.mp4", 5),
        ("thumb", "old/thumb.jpg", 3),
    ]
    assets = {keys.asset_of(r["key"]) for r in rows}
    assert len(assets) == 1 and next(iter(assets)).access == keys.PROTECTED
    assert rows[0]["key"].endswith("/original.mp4") and rows[1]["key"].endswith("/thumb.jpg")
    assert uploads == {rows[0]["key"]: (b"video", "video/mp4"), rows[1]["key"]: (b"jpg", "image/jpeg")}
    # 같은 원천을 다시 올리면 새 자리다 — 그래서 올리기 전에 find 로 먼저 찾는다
    assert placement.upload_asset(8, "content_media", files, s3_client=None)[0]["key"] != rows[0]["key"]


def test_public_kind_goes_under_the_public_prefix(uploads):
    [row] = placement.upload_asset(
        9, "profile_photo", [placement.SourceFile("original", "png", "ref", "image/png", b"x")],
        s3_client=None,
    )
    assert row["key"].startswith("api-svc/public/characters/9/")


def test_dry_run_uploads_nothing(tmp_path, uploads):
    missing = tmp_path / "big.mp4"
    missing.write_bytes(b"12345")
    rows = placement.upload_asset(
        8, "call_clip", [placement.SourceFile("original", "mp4", "ref", "video/mp4", missing)],
        s3_client=None, dry_run=True,
    )
    assert uploads == {} and rows[0]["size_byte"] == 5


def test_public_copy_has_its_own_source_ref():
    ref = "api-svc/characters/9/profile/abc/original.png"
    assert placement.scoped_ref(ref, "stage_photo") == ref
    assert placement.scoped_ref(ref, "anything_new") == ref
    assert placement.scoped_ref(ref, "profile_photo") == ref + "#profile_photo"


def test_variant_stays_in_the_assets_folder_once_the_source_is_relocated():
    source = keys.new_asset(6, "profile_photo").key("original", "png")
    assert placement.variant_asset(source) == keys.asset_of(source)
    assert placement.variant_asset(source).key("thumb", "jpg") == source.replace("original.png", "thumb.jpg")


def test_variant_of_an_old_layout_source_gets_a_new_protected_asset():
    old = "api-svc/characters/6/gallery/7e005bb6cb3190c1026b694cca192c50/original.mp4"
    asset = placement.variant_asset(old)
    assert (asset.access, asset.character_id) == (keys.PROTECTED, 6)
    assert "7e005bb6cb3190c1026b694cca192c50" not in asset.key("thumb", "jpg")
    with pytest.raises(ValueError):
        placement.variant_asset("api-svc/tts/voice/a.mp3")


async def test_find_matches_source_ref_whatever_layout_the_key_has(db):
    db.add_all([Media(id=1, media_type="video", status="ready"), Media(id=2, media_type="video", status="ready")])
    await db.flush()
    old = "api-svc/characters/8/gallery/digest/original.mp4"
    relocated = keys.new_asset(8, "content_media").key("original", "mp4")
    db.add_all([
        # 마이그레이션 127 직후: 키가 아직 옛 구조이고 source_ref 가 그 키다
        FileStore(media_id=1, variant_type="original", key=old, source_ref=old, size_byte=1),
        # 이전 잡이 지나간 뒤: 키는 새 자리, source_ref 는 옛 키 그대로
        FileStore(media_id=2, variant_type="original", key=relocated, source_ref="other/original.mp4", size_byte=1),
        # 화면에서 올린 파일은 원천 이름이 없다
        FileStore(media_id=2, variant_type="reverse", key="other/original.mp4x", size_byte=1),
    ])
    await db.flush()

    assert tuple((await db.execute(placement.find(old))).first()) == (1, old)
    assert tuple((await db.execute(placement.find("other/original.mp4"))).first()) == (2, relocated)
    assert (await db.execute(placement.find(relocated))).first() is None
    assert (await db.execute(placement.find("never/loaded.mp4"))).first() is None
