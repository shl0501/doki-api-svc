"""옛 구조 미디어를 접근 등급 구조로 옮기는 잡(ADR-0032).

지키는 것: 복사만 한다(옛 객체는 남는다) · 흐린 사본은 원본과 다른 공개 자산 · 프로필 사진만
public · 몇 번을 돌려도 같다 · 복사와 DB 교체 사이에 죽어도 같은 새 키로 이어 간다.
"""

import pytest
import sqlalchemy as sa
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.db.base import Base
from app.models import Character, FileStore, Media
from app.models.character.character_media import CharacterMedia, ProfileUsage
from app.models.shorts.shorts import Shorts
from app.services.storage import keys
from scripts import relocate_media as job


class FakeBucket:
    def __init__(self, objects):
        self.objects = set(objects)
        self.copies: list[tuple[str, str]] = []
        self.fail_on: str | None = None

    def copy(self, _client, source, target):
        if self.fail_on and self.fail_on in source:
            raise RuntimeError("boom")
        assert source in self.objects, source
        self.objects.add(target)
        self.copies.append((source, target))

    def list_keys(self, _client, prefix):
        return sorted(k for k in self.objects if k.startswith(prefix))


@pytest.fixture
def engine():
    engine = sa.create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE TABLE media_relocation (old_key VARCHAR(512) PRIMARY KEY, new_key VARCHAR(512) NOT NULL"
                " UNIQUE, state VARCHAR(16) NOT NULL DEFAULT 'planned', created_at DATETIME DEFAULT"
                " CURRENT_TIMESTAMP, updated_at DATETIME DEFAULT CURRENT_TIMESTAMP)"
            )
        )
        conn.execute(sa.insert(Character), [{"id": 6, "name": "c", "handle": "c"}])
    return engine


@pytest.fixture
def bucket(monkeypatch):
    from app.services.storage import s3

    fake = FakeBucket([])
    monkeypatch.setattr(s3, "copy", fake.copy)
    monkeypatch.setattr(s3, "list_keys", fake.list_keys)
    return fake


def _media(engine, bucket, files: dict[str, str], media_type="video") -> int:
    """미디어 하나와 그 파일들(variant -> 옛 키)."""
    with engine.begin() as conn:
        media_id = conn.execute(
            sa.insert(Media).values(media_type=media_type, status="ready").returning(Media.id)
        ).scalar_one()
        conn.execute(
            sa.insert(FileStore),
            [
                {"media_id": media_id, "variant_type": variant, "key": key, "source_ref": key, "size_byte": 1}
                for variant, key in files.items()
            ],
        )
    bucket.objects.update(files.values())
    return media_id


def _files(engine, media_id) -> dict[str, tuple[str, str]]:
    with engine.connect() as conn:
        rows = conn.execute(
            sa.select(FileStore.variant_type, FileStore.key, FileStore.source_ref).where(
                FileStore.media_id == media_id
            )
        ).all()
    return {variant: (key, ref) for variant, key, ref in rows}


H = "6965733974cf36f80775158a2efaf7e5"
VIDEO = f"api-svc/characters/6/gallery/{H}/original.mp4"
THUMB = f"api-svc/characters/6/shorts/{H}/thumb.jpg"
BLUR = f"api-svc/characters/6/shorts/{H}/thumb_blur.jpg"


def test_short_moves_to_one_protected_asset_and_blur_goes_public_elsewhere(engine, bucket):
    """제보된 모양: 축소본·흐린 사본이 shorts/, 영상이 gallery/ 의 같은 해시 폴더."""
    media_id = _media(engine, bucket, {"original": VIDEO, "thumb": THUMB, "thumb_blur": BLUR})

    stats = job.run(engine, s3_client=None)

    files = _files(engine, media_id)
    video, thumb, blur = files["original"][0], files["thumb"][0], files["thumb_blur"][0]
    assert stats["files"] == 3 and stats["failed"] == 0
    assert all(keys.is_canonical(k) for k in (video, thumb, blur))
    # 원본과 축소본은 한 자산(용도 폴더가 사라진다), 흐린 사본은 다른 공개 자산.
    assert keys.asset_of(video) == keys.asset_of(thumb)
    assert keys.asset_of(video).access == keys.PROTECTED
    assert keys.asset_of(blur).access == keys.PUBLIC
    assert keys.asset_of(blur).asset_id != keys.asset_of(video).asset_id
    assert blur.endswith("/blur.jpg") and video.endswith("/original.mp4")
    # 새 주소 어디에도 옛 폴더 이름이 없다.
    assert all(H not in k for k in (video, thumb, blur))
    # 옛 키는 판별 값으로 남고, 옛 객체도 그대로 있다.
    assert files["original"][1] == VIDEO
    assert {VIDEO, THUMB, BLUR} <= bucket.objects


def test_second_run_does_nothing(engine, bucket):
    _media(engine, bucket, {"original": VIDEO, "thumb": THUMB})
    job.run(engine, s3_client=None)
    copies = list(bucket.copies)

    stats = job.run(engine, s3_client=None)

    assert stats == {"media": 0, "files": 0, "split": 0, "failed": 0, "left": 0}
    assert bucket.copies == copies


def test_resumes_with_the_same_keys_after_a_failed_copy(engine, bucket):
    media_id = _media(engine, bucket, {"original": VIDEO, "thumb": THUMB})
    bucket.fail_on = "thumb.jpg"
    assert job.run(engine, s3_client=None)["failed"] == 1
    # 원본은 복사됐지만 DB 는 아직 옛 키다 — 변형을 한꺼번에 바꾼다.
    assert _files(engine, media_id)["original"][0] == VIDEO
    first_target = bucket.copies[0][1]

    bucket.fail_on = None
    assert job.run(engine, s3_client=None)["failed"] == 0

    files = _files(engine, media_id)
    assert files["original"][0] == first_target
    assert keys.asset_of(files["thumb"][0]) == keys.asset_of(first_target)
    # 원본은 한 번만 복사됐다.
    assert [s for s, _ in bucket.copies].count(VIDEO) == 1


def test_profile_only_media_goes_public_and_everything_else_protected(engine, bucket):
    profile = _media(engine, bucket, {"original": "api-svc/characters/6/profile/aaa/original.png"}, "image")
    stage = _media(engine, bucket, {"original": "api-svc/characters/6/profile/bbb/original.png"}, "image")
    loose = _media(engine, bucket, {"original": "api-svc/characters/6/chat/night__selfie/original.png"}, "image")
    with engine.begin() as conn:
        conn.execute(
            sa.insert(CharacterMedia),
            [{"character_id": 6, "media_id": profile, "usage_type": ProfileUsage.PROFILE_PHOTO, "content_order": 0}],
        )
        conn.execute(
            sa.insert(CharacterMedia),
            [{"character_id": 6, "media_id": stage, "usage_type": ProfileUsage.EXPLORE_VIDEO, "content_order": 0}],
        )

    job.run(engine, s3_client=None)

    public_key, public_ref = _files(engine, profile)["original"]
    assert keys.asset_of(public_key).access == keys.PUBLIC
    # 적재 잡(set_profile_photos)이 이 값으로 "공개 사본이 이미 있다"를 알아본다.
    assert public_ref == "api-svc/characters/6/profile/aaa/original.png#profile_photo"
    assert keys.asset_of(_files(engine, stage)["original"][0]).access == keys.PROTECTED
    chat = _files(engine, loose)["original"][0]
    assert keys.asset_of(chat).access == keys.PROTECTED and "night__selfie" not in chat


def test_profile_photo_sharing_a_media_is_split_into_its_own_public_media(engine, bucket):
    """프로필 사진이 쇼츠와 미디어를 나눠 쓰면, 원본은 protected 로 가고 프로필용만 공개 사본을 얻는다."""
    old = "api-svc/characters/6/profile/ccc/original.png"
    shared = _media(engine, bucket, {"original": old}, "image")
    with engine.begin() as conn:
        conn.execute(
            sa.insert(CharacterMedia),
            [{"character_id": 6, "media_id": shared, "usage_type": ProfileUsage.PROFILE_PHOTO, "content_order": 0}],
        )
        conn.execute(sa.insert(Shorts), [{"character_id": 6, "media_id": shared}])

    stats = job.run(engine, s3_client=None)
    assert stats["split"] == 1 and stats["failed"] == 0

    with engine.connect() as conn:
        profile_media = conn.execute(
            sa.select(CharacterMedia.media_id).where(CharacterMedia.usage_type == ProfileUsage.PROFILE_PHOTO)
        ).scalar_one()
        shorts_media = conn.execute(sa.select(Shorts.media_id)).scalar_one()
    assert profile_media != shared and shorts_media == shared
    split_key, split_ref = _files(engine, profile_media)["original"]
    assert keys.asset_of(split_key).access == keys.PUBLIC
    assert split_ref == f"{old}#profile_photo"
    assert keys.asset_of(_files(engine, shared)["original"][0]).access == keys.PROTECTED

    # 다시 돌려도 또 떼어 내지 않는다.
    assert job.run(engine, s3_client=None) == {"media": 0, "files": 0, "split": 0, "failed": 0, "left": 0}


def test_lipsync_folder_moves_whole(engine, bucket):
    clip = "api-svc/characters/6/calls/idle_01__e51/original.mp4"
    manifest = "api-svc/characters/6/lipsync/idle_01/manifest.json"
    media_id = _media(engine, bucket, {"original": clip, "lipsync_manifest": manifest})
    bucket.objects.update(
        {
            "api-svc/characters/6/lipsync/idle_01/init.mp4",
            "api-svc/characters/6/lipsync/idle_01/silent/seg-000.m4s",
            "api-svc/characters/6/lipsync/idle_010/manifest.json",  # 이름이 앞부분만 같은 다른 세트
        }
    )

    job.run(engine, s3_client=None)

    new_manifest = _files(engine, media_id)["lipsync_manifest"][0]
    folder = new_manifest.rsplit("/", 1)[0]
    assert keys.is_canonical(new_manifest) and "idle_01" not in new_manifest
    assert {f"{folder}/manifest.json", f"{folder}/init.mp4", f"{folder}/silent/seg-000.m4s"} <= bucket.objects
    assert not any("idle_010" in s for s, _ in bucket.copies)


def test_stops_when_the_time_budget_is_spent_and_the_next_run_continues(engine, bucket):
    """배포는 잡을 10분만 기다린다. 다 못 옮겨도 정상 종료하고 다음 실행이 이어 한다."""
    ids = [
        _media(engine, bucket, {"original": f"api-svc/characters/6/gallery/g{i}/original.mp4"})
        for i in range(3)
    ]
    ticks = iter([0, 0, 100, 100, 100])

    stats = job.run(engine, s3_client=None, max_seconds=50, clock=lambda: next(ticks))

    assert stats["media"] == 1 and stats["left"] == 2 and stats["failed"] == 0
    assert job.run(engine, s3_client=None)["media"] == 2
    assert all(keys.is_canonical(_files(engine, i)["original"][0]) for i in ids)


def test_seeded_rows_get_their_source_ref_filled(engine, bucket):
    """시드 번들에는 source_ref 가 없다. 채워 주지 않으면 뒤의 적재 잡이 같은 원천을 또 올린다."""
    media_id = _media(engine, bucket, {"original": VIDEO})
    with engine.begin() as conn:
        conn.execute(sa.update(FileStore).values(source_ref=None))

    job.run(engine, s3_client=None, limit=0)

    assert _files(engine, media_id)["original"] == (VIDEO, VIDEO)


def test_dry_run_changes_nothing(engine, bucket):
    media_id = _media(engine, bucket, {"original": VIDEO})

    job.run(engine, s3_client=None, dry_run=True)

    assert _files(engine, media_id)["original"][0] == VIDEO
    assert bucket.copies == []
