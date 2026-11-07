"""만남 전 이야기의 사진을 미디어로 잇기(ADR-0032).

지키는 것: 사진 주소는 미디어의 파일 키로 만든다(행에 적힌 절대 URL 을 내려주지 않는다) ·
그림은 공개 자산 한 곳에 한 번만 올라간다 · 원본이 어디에도 없으면 멈춘다.
"""

import pytest
import sqlalchemy as sa
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401
from app.db.base import Base
from app.models import Character, FileStore
from app.models.character.character_stage import CharacterStage
from app.models.character.character_stage_intro_page import CharacterStageIntroPage as Page
from app.models.character.character_stage_intro_panel import CharacterStageIntroPanel as Panel
from app.services.storage import keys
from scripts import story_card_images as job

H1 = "c254be327f234908b4de270198a61997"
H2 = "0abdf3e42c8daf46c523321cd1e04b6d"
NAME1 = f"api-svc/characters/2/stage_intro/{H1}/original.png"
URL1 = f"https://d2vnjr9ky4ygi1.cloudfront.net/{NAME1}"
NAME2 = f"api-svc/characters/2/stage_intro/{H2}/original.png"
URL2 = f"https://d2vnjr9ky4ygi1.cloudfront.net/{NAME2}"


class FakeBucket:
    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.puts: list[str] = []

    def exists(self, _client, key):
        return key in self.objects

    def get_bytes(self, _client, key):
        return self.objects[key]

    def put_bytes(self, _client, *, key, content, content_type):
        assert keys.is_canonical(key), key
        self.objects[key] = content
        self.puts.append(key)
        return key


@pytest.fixture
def bucket(monkeypatch, tmp_path):
    from app.services.storage import s3

    fake = FakeBucket()
    for name in ("exists", "get_bytes", "put_bytes"):
        monkeypatch.setattr(s3, name, getattr(fake, name))
    monkeypatch.setattr(job, "UPLOADS", tmp_path)
    return fake


@pytest.fixture
def conn():
    engine = sa.create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with engine.begin() as c:
        c.execute(sa.insert(Character), [{"id": 2, "name": "c", "handle": "c"}])
        c.execute(sa.insert(CharacterStage), [{"id": 20, "character_id": 2, "stage_no": 1, "mode": "FREE_CHAT", "entry_relationship_stage": "STRANGER"}])
        yield c


def _panel(conn, no, image):
    conn.execute(
        sa.insert(Panel),
        [{"character_stage_id": 20, "locale": "ko", "panel_no": no, "panel_type": "PHOTO", "image_url": image}],
    )


def _linked_key(conn, table, row_filter):
    return conn.execute(
        sa.select(FileStore.key, FileStore.source_ref)
        .join(table, table.image_media_id == FileStore.media_id)
        .where(row_filter)
    ).one()


def test_name_drops_the_host():
    """어느 CDN 을 가리켰는지는 그림의 이름이 아니다."""
    assert job.source_name(URL1) == NAME1
    assert job.source_name(f"https://cdn.dev.dokilabs.com/{NAME1}?x=1") == NAME1
    assert job.source_name(NAME1) == NAME1


def test_image_already_in_the_bucket_becomes_a_public_media(conn, bucket):
    bucket.objects[NAME1] = b"png-bytes"
    _panel(conn, 1, URL1)

    assert job.link_story_images(conn, s3_client=None) == 1

    key, ref = _linked_key(conn, Panel, Panel.panel_no == 1)
    asset = keys.asset_of(key)
    assert asset.access == keys.PUBLIC and asset.character_id == 2
    assert H1 not in key and key.endswith("/original.png")
    assert ref == f"{NAME1}#story_card"
    assert bucket.objects[key] == b"png-bytes"
    # 옛 자리의 원본은 그대로 둔다.
    assert NAME1 in bucket.objects


def test_new_cut_comes_from_the_repo_folder(conn, bucket, tmp_path):
    (tmp_path / f"2-{H2}.png").write_bytes(b"local")
    _panel(conn, 1, URL2)

    job.link_story_images(conn, s3_client=None)

    key, _ = _linked_key(conn, Panel, Panel.panel_no == 1)
    assert bucket.objects[key] == b"local"


def test_same_image_is_uploaded_once_and_shared_across_rows_and_runs(conn, bucket):
    """같은 그림이 언어별 패널과 옛 넘김 장에 함께 나온다. 배포마다 행이 다시 쓰여도 또 올리지 않는다."""
    bucket.objects[NAME1] = b"x"
    _panel(conn, 1, URL1)
    conn.execute(
        sa.insert(Panel),
        [{"character_stage_id": 20, "locale": "en", "panel_no": 1, "panel_type": "PHOTO", "image_url": URL1}],
    )
    conn.execute(sa.insert(Page), [{"character_stage_id": 20, "page_no": 1, "title": "t", "image_url": URL1}])

    assert job.link_story_images(conn, s3_client=None) == 3
    assert len(bucket.puts) == 1
    media_ids = set(conn.execute(sa.select(Panel.image_media_id)).scalars()) | set(
        conn.execute(sa.select(Page.image_media_id)).scalars()
    )
    assert len(media_ids) == 1

    # 배포 잡이 패널을 통째로 다시 쓴 상황.
    conn.execute(sa.delete(Panel))
    _panel(conn, 1, URL1)
    assert job.link_story_images(conn, s3_client=None) == 1
    assert len(bucket.puts) == 1
    assert set(conn.execute(sa.select(Panel.image_media_id)).scalars()) == media_ids


def test_missing_source_stops_instead_of_leaving_a_blank_photo(conn, bucket):
    _panel(conn, 1, URL1)

    with pytest.raises(RuntimeError, match="source missing"):
        job.link_story_images(conn, s3_client=None)


def test_dry_run_writes_nothing(conn, bucket):
    bucket.objects[NAME1] = b"x"
    _panel(conn, 1, URL1)

    assert job.link_story_images(conn, s3_client=None, dry_run=True) == 0

    assert bucket.puts == []
    assert conn.execute(sa.select(Panel.image_media_id)).scalar_one() is None
