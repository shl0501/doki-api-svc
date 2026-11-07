"""대표 사진 축소본 잡(character-media 끝) — 축소본이 없는 대표 사진만 만들고, 몇 번을 돌려도 같다.

지키는 것: 짧은 변 512 이하 JPEG · 원본과 같은 자산 폴더 · 대표 사진만(다른 자리 제외) ·
한 장이 실패해도 나머지는 만든다 · S3 가 없으면 아무것도 하지 않는다(배포를 막지 않는다).
"""

import io

import pytest
import sqlalchemy as sa
from PIL import Image
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.db.base import Base
from app.models import Character, FileStore, Media
from app.models.character.character_media import CharacterMedia, ProfileUsage
from app.services.media.thumbs import THUMB, shrink_image
from app.services.storage import keys
from scripts import build_profile_thumbs as job


def _png(w: int, h: int, mode: str = "RGB") -> bytes:
    buf = io.BytesIO()
    color = (200, 100, 50, 0) if mode == "RGBA" else (200, 100, 50)
    Image.new(mode, (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def test_shrink_image_caps_short_side_and_never_upscales():
    body, w, h = shrink_image(_png(1024, 1536))
    assert (w, h) == (512, 768)
    with Image.open(io.BytesIO(body)) as img:
        assert img.format == "JPEG" and img.size == (512, 768)

    # 가로 사진도 짧은 변(세로) 기준
    _, w, h = shrink_image(_png(2000, 1000))
    assert (w, h) == (1024, 512)

    # 이미 작은 그림은 키우지 않는다
    _, w, h = shrink_image(_png(300, 400))
    assert (w, h) == (300, 400)


def test_shrink_image_puts_transparency_on_white():
    body, _, _ = shrink_image(_png(600, 600, mode="RGBA"))
    with Image.open(io.BytesIO(body)) as img:
        r, g, b = img.convert("RGB").getpixel((10, 10))
    assert min(r, g, b) > 240, "투명 픽셀이 검게 뜨면 안 된다"


ORIGINAL_10 = keys.new_asset(10, "profile_photo").key("original", "png")
ORIGINAL_11 = keys.new_asset(11, "profile_photo").key("original", "png")
OTHER_11 = keys.new_asset(11, "profile_video").key("original", "png")
HAS_THUMB_1 = keys.new_asset(1, "profile_photo")


@pytest.fixture
def engine():
    engine = sa.create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(sa.insert(Character), [
            {"id": i, "name": f"c{i}", "handle": f"c{i}"} for i in (1, 10, 11)
        ])
        conn.execute(sa.insert(Media), [
            {"id": m, "media_type": "image", "status": "ready"} for m in (100, 110, 111, 112)
        ])
        conn.execute(sa.insert(FileStore), [
            # 캐릭터 1: 예전에 만든 축소본이 이미 있다
            {"media_id": 100, "variant_type": "original", "key": HAS_THUMB_1.key("original", "png"), "size_byte": 1},
            {"media_id": 100, "variant_type": THUMB, "key": HAS_THUMB_1.key(THUMB, "jpg"), "size_byte": 1},
            # 캐릭터 10·11: 배포 잡으로 얹은 대표 사진, 원본만 있다
            {"media_id": 110, "variant_type": "original", "key": ORIGINAL_10, "size_byte": 2_000_000},
            {"media_id": 111, "variant_type": "original", "key": ORIGINAL_11, "size_byte": 2_000_000},
            # 캐릭터 11 의 다른 자리(탐색 대표 영상 자리) — 대표 사진이 아니라 대상이 아니다
            {"media_id": 112, "variant_type": "original", "key": OTHER_11, "size_byte": 2_000_000},
        ])
        conn.execute(sa.insert(CharacterMedia), [
            {"character_id": 1, "media_id": 100, "usage_type": ProfileUsage.PROFILE_PHOTO, "content_order": 0},
            {"character_id": 10, "media_id": 110, "usage_type": ProfileUsage.PROFILE_PHOTO, "content_order": 0},
            {"character_id": 11, "media_id": 111, "usage_type": ProfileUsage.PROFILE_PHOTO, "content_order": 0},
            {"character_id": 11, "media_id": 112, "usage_type": ProfileUsage.EXPLORE_VIDEO, "content_order": 0},
        ])
    return engine


@pytest.fixture
def bucket(monkeypatch):
    from app.services.storage import s3

    objects = {ORIGINAL_10: _png(1024, 1536), ORIGINAL_11: _png(1536, 1536), OTHER_11: _png(10, 10)}
    stored: dict[str, tuple[bytes, str]] = {}

    def put(_client, *, key, content, content_type):
        assert key not in stored, "같은 축소본을 두 번 올리지 않는다"
        stored[key] = (content, content_type)
        return key

    def urlopen(*args, **kwargs):
        raise AssertionError("S3 에서 읽히면 CDN 으로 가지 않는다")

    monkeypatch.setattr(s3, "s3_enabled", lambda: True)
    monkeypatch.setattr(s3, "get_bytes", lambda _client, key: objects[key])
    monkeypatch.setattr(s3, "put_bytes", put)
    monkeypatch.setattr(job, "urlopen", urlopen)
    return objects, stored


def _thumbs(engine):
    with engine.connect() as conn:
        return {
            r.media_id: r
            for r in conn.execute(sa.select(FileStore).where(FileStore.variant_type == THUMB))
        }


def test_builds_missing_profile_thumbs_once_next_to_original(engine, bucket):
    _, stored = bucket

    assert job.build(engine, s3_client=None, dry_run=True) == (0, 0)
    assert stored == {}

    assert job.build(engine, s3_client=None) == (2, 0)
    thumbs = _thumbs(engine)
    assert set(thumbs) == {100, 110, 111}  # 대표 사진이 아닌 자리(112)는 만들지 않는다
    for media_id, original in ((110, ORIGINAL_10), (111, ORIGINAL_11)):
        row = thumbs[media_id]
        # 원본과 같은 자산 폴더(공개 등급)의 thumb.jpg
        assert keys.asset_of(row.key) == keys.asset_of(original)
        assert row.key.endswith("/thumb.jpg") and row.key.startswith("api-svc/public/")
        body, content_type = stored[row.key]
        assert content_type == "image/jpeg" and row.size_byte == len(body)
        assert min(row.width, row.height) == 512
    assert (thumbs[110].width, thumbs[110].height) == (512, 768)

    # 다시 돌려도 올리지도 넣지도 않는다
    assert job.build(engine, s3_client=None) == (0, 0)
    assert len(stored) == 2 and set(_thumbs(engine)) == {100, 110, 111}


def test_one_failure_does_not_stop_the_rest(engine, bucket, monkeypatch):
    objects, stored = bucket
    objects[ORIGINAL_10] = b"not an image"

    assert job.build(engine, s3_client=None) == (1, 1)
    assert set(_thumbs(engine)) == {100, 111}
    # 실패한 것은 다음 배포가 다시 시도한다
    objects[ORIGINAL_10] = _png(800, 1200)
    assert job.build(engine, s3_client=None) == (1, 0)
    assert set(_thumbs(engine)) == {100, 110, 111}


def test_falls_back_to_cdn_when_s3_read_is_denied(engine, bucket, monkeypatch):
    from app.services.storage import s3

    objects, _ = bucket
    cdn_reads: list[str] = []

    def denied(_client, key):
        raise s3.StorageError("AccessDenied")

    class Res(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def urlopen(url, timeout):
        cdn_reads.append(url)
        key = next(k for k in objects if url.endswith(k))
        return Res(objects[key])

    monkeypatch.setattr(s3, "get_bytes", denied)
    monkeypatch.setattr(job, "urlopen", urlopen)
    assert job.build(engine, s3_client=None) == (2, 0)
    assert len(cdn_reads) == 2


def test_without_s3_it_does_nothing(engine, monkeypatch):
    from app.services.storage import s3

    def unexpected(*args, **kwargs):
        raise AssertionError("S3 가 없으면 읽지도 올리지도 않는다")

    monkeypatch.setattr(s3, "s3_enabled", lambda: False)
    monkeypatch.setattr(s3, "get_bytes", unexpected)
    monkeypatch.setattr(s3, "put_bytes", unexpected)
    assert job.build(engine, s3_client=None) == (0, 2)
    assert set(_thumbs(engine)) == {100}
