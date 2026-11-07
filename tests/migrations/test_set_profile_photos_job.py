"""대표 사진 잡 — 대표 사진은 공개 등급의 자기 미디어를 갖고, 자리가 없는 새 캐릭터에는 자리를 만든다."""

import psycopg
import pytest

from app.services.storage import keys
from tests.migrations.conftest import _rows, _upgrade

CHAERIN_KEY = "6ee7a3f6a8e01fec61f0e3f0ae245212"
JIAN_STAGE_KEY = "api-svc/characters/8/stage/1679276ff5b24399bc4684c17d0f8f76/original.png"
CHAERIN_REF = f"api-svc/characters/9/profile/{CHAERIN_KEY}/original.png"

LINKED = (
    "SELECT cm.character_id, cm.content_order, cm.media_id, f.key, f.source_ref FROM character_media cm "
    "JOIN file_store f ON f.media_id = cm.media_id AND f.variant_type='original' "
    "WHERE cm.usage_type='profile_photo' ORDER BY cm.character_id"
)


def _seed(url, *, source_ref=True):
    with psycopg.connect(url) as c:
        # 서지안: 대표 사진 자리가 있고, 표가 가리키는 그림은 단계 사진으로 이미 있다(레포에는 파일이 없다)
        c.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (8,'서지안','seo-jian',gen_random_uuid())")
        c.execute("INSERT INTO character_stage(id,character_id,stage_no,stage_uid,mode,entry_relationship_stage,turn_limit) "
                  "VALUES (83,8,3,gen_random_uuid(),'MISSION','FLIRTING',10)")
        c.execute("INSERT INTO media(id,media_type,status) VALUES (800,'image','ready'),(801,'image','ready')")
        # source_ref: 마이그레이션 127 이 옛 키로 채운 모습. 시드로 들어온 행은 비어 있다.
        thumb_key = JIAN_STAGE_KEY.replace("original.png", "thumb.jpg")
        c.execute("INSERT INTO file_store(media_id,variant_type,key,source_ref,size_byte) VALUES "
                  "(800,'original','api-svc/characters/8/profile/old/original.png',NULL,1),"
                  "(801,'thumb',%s,%s,1),(801,'original',%s,%s,1)",
                  (thumb_key, thumb_key if source_ref else None, JIAN_STAGE_KEY, JIAN_STAGE_KEY if source_ref else None))
        c.execute("INSERT INTO character_media(character_id,media_id,usage_type,content_order,character_stage_id) VALUES "
                  "(8,800,'profile_photo',0,NULL),(8,801,'stage_photo',3,83)")
        # 남규리: 대표 사진 자리가 없다
        c.execute("INSERT INTO character(id,name,handle,character_uid,is_active) VALUES (9,'남규리','yoon-chaerin',gen_random_uuid(),false)")


def _s3(monkeypatch):
    from app.services.storage import s3

    stored: dict[str, tuple[bytes, str]] = {}
    read: list[str] = []

    def put(_client, *, key, content, content_type):
        assert key not in stored, "같은 원천을 두 번 올리지 않는다"
        stored[key] = (content, content_type)
        return key

    def get(_client, key):
        read.append(key)
        return b"stage-photo-bytes"

    def no_exists(_client, key):
        raise AssertionError("이미 올렸는지는 S3 가 아니라 file_store.source_ref 로 판별한다")

    monkeypatch.setattr(s3, "put_bytes", put)
    monkeypatch.setattr(s3, "get_bytes", get)
    monkeypatch.setattr(s3, "exists", no_exists)
    return stored, read


def test_profile_photo_gets_its_own_public_media_and_rerun_is_a_noop(migration_db, monkeypatch):
    from scripts import set_profile_photos as job

    _upgrade("head")
    _seed(migration_db)
    stored, read = _s3(monkeypatch)

    assert job.main(["--dry-run"]) == 0
    assert stored == {} and read == []
    assert job.main([]) == 0
    first = _rows(migration_db, LINKED)
    uploads = dict(stored)
    assert job.main([]) == 0  # 다시 돌려도 올리지도 넣지도 않는다
    assert _rows(migration_db, LINKED) == first and stored == uploads

    jian, gyuri = first
    assert (jian["character_id"], gyuri["character_id"]) == (8, 9)
    # 서지안: 단계 사진의 미디어(801)를 함께 가리키지 않는다. 그 원본을 읽어 만든 공개 사본이 자기 미디어다.
    assert jian["media_id"] not in (800, 801)
    assert jian["source_ref"] == JIAN_STAGE_KEY + "#profile_photo"
    assert read == [JIAN_STAGE_KEY]
    assert stored[jian["key"]] == (b"stage-photo-bytes", "image/png")
    # 남규리: 레포의 새 그림. 예전 그림(77c295ba…)은 폴더에 남아 있어도 표에 없으니 올리지 않는다.
    assert gyuri["source_ref"] == CHAERIN_REF + "#profile_photo" and gyuri["content_order"] == 0
    assert stored[gyuri["key"]][1] == "image/png"
    assert len(stored) == 2
    for row in first:
        asset = keys.asset_of(row["key"])
        assert asset is not None and asset.access == keys.PUBLIC and asset.character_id == row["character_id"]
        assert row["source_ref"].split("/")[-2] not in row["key"]
    # 단계 사진은 제 미디어와 옛 키 그대로다 — 옮기는 일은 이전 잡이 한다
    assert _rows(migration_db, "SELECT cm.media_id, f.key FROM character_media cm JOIN file_store f ON f.media_id = cm.media_id "
                               "AND f.variant_type='original' WHERE cm.usage_type='stage_photo'") == [{"media_id": 801, "key": JIAN_STAGE_KEY}]
    assert _rows(migration_db, "SELECT count(*) AS n FROM media")[0]["n"] == 4


def test_seeded_row_without_source_ref_is_found_by_its_old_key(migration_db, monkeypatch):
    from scripts import set_profile_photos as job

    _upgrade("head")
    _seed(migration_db, source_ref=False)
    stored, read = _s3(monkeypatch)
    monkeypatch.setattr(job, "PROFILE_PHOTOS", {"서지안": job.PROFILE_PHOTOS["서지안"]})

    for _ in range(2):
        assert job.main([]) == 0
    assert read == [JIAN_STAGE_KEY] and len(stored) == 1
    assert _rows(migration_db, LINKED)[0]["source_ref"] == JIAN_STAGE_KEY + "#profile_photo"


def test_missing_picture_stops_the_job(migration_db, monkeypatch):
    from scripts import set_profile_photos as job

    _upgrade("head")
    with psycopg.connect(migration_db) as c:
        c.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (8,'서지안','seo-jian',gen_random_uuid())")
    _s3(monkeypatch)
    with pytest.raises(SystemExit, match="자산을 찾지 못했다"):
        job.main([])
