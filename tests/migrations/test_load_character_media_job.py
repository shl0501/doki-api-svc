"""캐릭터 영상 잡 — 영상 두 벌을 올리고, 대표 영상·단계 영상 자리를 만들거나 다시 가리킨다."""

import psycopg
import pytest

from tests.migrations.conftest import _rows, _upgrade


def test_explore_and_stage_preview_are_created_and_repeatable(migration_db, monkeypatch):
    from app.services.storage import s3
    from scripts import load_character_media as job

    _upgrade("head")
    with psycopg.connect(migration_db) as c:
        c.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (9,'남규리','yoon-chaerin',gen_random_uuid())")
        c.execute("INSERT INTO character_stage(id,character_id,stage_no,stage_uid,mode,entry_relationship_stage,turn_limit) "
                  "VALUES (91,9,1,gen_random_uuid(),'MISSION','STRANGER',10)")
    stored: dict[str, int] = {}
    monkeypatch.setattr(s3, "exists", lambda key: key in stored)
    monkeypatch.setattr(s3, "put_bytes", lambda *, key, content, content_type: stored.setdefault(key, len(content)) and key)

    for _ in range(2):
        assert job.main([]) == 0

    digest = "899ad235df9b3c43548149e0bef048b6"
    assert {f"api-svc/characters/9/profile/{digest}/original.mp4",
            f"api-svc/characters/9/profile/{digest}/standard.mp4"} <= set(stored)
    rows = _rows(migration_db,
        "SELECT cm.usage_type, cm.character_stage_id, f.variant_type FROM character_media cm "
        "JOIN file_store f ON f.media_id = cm.media_id ORDER BY cm.usage_type, f.variant_type")
    assert rows == [
        {"usage_type": "explore_video", "character_stage_id": None, "variant_type": "original"},
        {"usage_type": "explore_video", "character_stage_id": None, "variant_type": "standard"},
        {"usage_type": "stage_preview", "character_stage_id": 91, "variant_type": "original"},
        {"usage_type": "stage_preview", "character_stage_id": 91, "variant_type": "standard"},
    ]
    # 두 자리가 같은 영상 하나를 가리킨다
    assert _rows(migration_db, "SELECT count(DISTINCT media_id) AS n FROM character_media")[0]["n"] == 1
    assert _rows(migration_db, "SELECT media_type FROM media")[0]["media_type"] == "video"


def test_missing_character_is_skipped(migration_db, monkeypatch):
    from app.services.storage import s3
    from scripts import load_character_media as job

    _upgrade("head")
    monkeypatch.setattr(s3, "exists", lambda key: True)
    assert job.main([]) == 0
    assert _rows(migration_db, "SELECT id FROM character_media") == []


def test_existing_explore_video_is_repointed_not_duplicated(migration_db, monkeypatch):
    from app.services.storage import s3
    from scripts import load_character_media as job

    _upgrade("head")
    with psycopg.connect(migration_db) as c:
        c.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (2,'이서연','lee-seoyeon',gen_random_uuid())")
        c.execute("INSERT INTO media(id,media_type,status) VALUES (700,'video','ready')")
        c.execute("INSERT INTO file_store(media_id,variant_type,key,size_byte) VALUES (700,'original','api-svc/characters/2/profile/old/original.mp4',1)")
        c.execute("INSERT INTO character_media(character_id,media_id,usage_type,content_order) VALUES (2,700,'explore_video',0)")
    monkeypatch.setattr(s3, "exists", lambda key: False)
    monkeypatch.setattr(s3, "put_bytes", lambda *, key, content, content_type: key)
    assert job.main([]) == 0
    rows = _rows(migration_db,
        "SELECT f.key FROM character_media cm JOIN file_store f ON f.media_id = cm.media_id AND f.variant_type='original' "
        "WHERE cm.character_id = 2 AND cm.usage_type = 'explore_video'")
    assert rows == [{"key": "api-svc/characters/2/profile/d593f93d30323a5e6b6fbd5ac71b2b06/original.mp4"}]


def test_stage_photo_uploads_an_image_and_makes_image_media(migration_db, monkeypatch):
    """사진 자리(stage_photo)는 사진 한 장을 올리고 image 미디어로 만든다(강하린 1단계 사진)."""
    from app.services.storage import s3
    from scripts import load_character_media as job

    _upgrade("head")
    with psycopg.connect(migration_db) as c:
        c.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (10,'강하린','kang-harin',gen_random_uuid())")
        c.execute("INSERT INTO character_stage(id,character_id,stage_no,stage_uid,mode,entry_relationship_stage,turn_limit) "
                  "VALUES (101,10,1,gen_random_uuid(),'MISSION','STRANGER',10)")
    stored: dict[str, str] = {}
    monkeypatch.setattr(s3, "exists", lambda key: key in stored)
    monkeypatch.setattr(s3, "put_bytes", lambda *, key, content, content_type: stored.setdefault(key, content_type) and key)

    for _ in range(2):
        assert job.main([]) == 0

    key = "api-svc/characters/10/profile/fdfc152ea4f4f5cca2c37fdb55cce8e1/original.png"
    assert stored[key] == "image/png"
    rows = _rows(migration_db,
        "SELECT cm.usage_type, cm.character_stage_id, m.media_type, f.variant_type FROM character_media cm "
        "JOIN media m ON m.id = cm.media_id JOIN file_store f ON f.media_id = cm.media_id "
        "WHERE cm.usage_type = 'stage_photo'")
    assert rows == [{"usage_type": "stage_photo", "character_stage_id": 101, "media_type": "image", "variant_type": "original"}]


def test_handle_photos_use_real_ids_and_keep_profile_and_stages_separate(migration_db, monkeypatch):
    """id를 추측하지 않고 대표 사진·1~3단계를 각 원본에 연결한다."""
    import hashlib
    from app.services.storage import s3
    from scripts import load_character_media as job

    _upgrade("head")
    with psycopg.connect(migration_db) as c:
        # 실제 번호와 표시 이름이 달라도 handle로 찾는다.
        c.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (42,'표시 이름 수정','han-jiwoo',gen_random_uuid())")
        c.execute("INSERT INTO character_stage(id,character_id,stage_no,stage_uid,mode,entry_relationship_stage,turn_limit) "
                  "VALUES (421,42,1,gen_random_uuid(),'MISSION','STRANGER',10),"
                  "(422,42,2,gen_random_uuid(),'MISSION','ACQUAINTANCE',10),"
                  "(423,42,3,gen_random_uuid(),'MISSION','FLIRTING',10)")
    entries = [entry for entry in job.ENTRIES if entry[3].startswith("han-jiwoo-") and entry[1] in job.ProfileUsage.IMAGE_ONLY]
    assert len(entries) == 4
    monkeypatch.setattr(job, "ENTRIES", entries)
    stored: dict[str, bytes] = {}
    monkeypatch.setattr(s3, "exists", lambda key: key in stored)

    def put(*, key, content, content_type):
        assert content_type == "image/png"
        assert hashlib.md5(content).hexdigest() == key.split("/")[-2]
        stored[key] = content
        return key

    monkeypatch.setattr(s3, "put_bytes", put)
    assert job.main(["--dry-run"]) == 0
    assert stored == {}
    assert _rows(migration_db, "SELECT id FROM character_media") == []
    for _ in range(2):
        assert job.main([]) == 0
    rows = _rows(migration_db,
        "SELECT cm.usage_type,cm.character_stage_id,f.key,m.media_type FROM character_media cm "
        "JOIN file_store f ON f.media_id=cm.media_id JOIN media m ON m.id=cm.media_id "
        "WHERE cm.character_id=42 ORDER BY cm.usage_type,cm.character_stage_id")
    expected = {
        (usage, 420 + stage_no if stage_no is not None else None):
        f"api-svc/characters/42/profile/{folder.rsplit('-',1)[1]}/original.png"
        for _, usage, stage_no, folder in entries
    }
    assert len(rows) == 4
    assert {(row["usage_type"],row["character_stage_id"]):row["key"] for row in rows} == expected
    assert all(row["media_type"] == "image" for row in rows)
    assert len(stored) == 4
    assert _rows(migration_db,"SELECT count(*) n FROM media")[0]["n"] == 4
    assert _rows(migration_db,"SELECT count(*) n FROM file_store")[0]["n"] == 4


def test_missing_handle_character_skips_upload_and_registration(migration_db, monkeypatch):
    from app.services.storage import s3
    from scripts import load_character_media as job

    _upgrade("head")
    monkeypatch.setattr(job, "ENTRIES", [e for e in job.ENTRIES if e[3].startswith("han-jiwoo-")])

    def unexpected(*args, **kwargs):
        raise AssertionError("캐릭터가 없는 환경에서는 S3를 호출하면 안 된다")

    monkeypatch.setattr(s3, "exists", unexpected)
    monkeypatch.setattr(s3, "put_bytes", unexpected)
    assert job.main([]) == 0
    assert _rows(migration_db,"SELECT id FROM character_media") == []


@pytest.mark.parametrize("stage_no", [1, 2])
def test_handle_outcomes_use_the_selected_stage_videos(migration_db, monkeypatch, stage_no):
    import hashlib
    from app.services.storage import s3
    from scripts import load_character_media as job

    _upgrade("head")
    with psycopg.connect(migration_db) as c:
        c.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (42,'표시 이름 수정','han-jiwoo',gen_random_uuid())")
        c.execute("INSERT INTO character_stage(id,character_id,stage_no,stage_uid,mode,entry_relationship_stage,turn_limit) VALUES (421,42,1,gen_random_uuid(),'MISSION','STRANGER',10), (422,42,2,gen_random_uuid(),'MISSION','ACQUAINTANCE',10)")
    entries = [e for e in job.ENTRIES if e[3].startswith("han-jiwoo-") and e[1] in {job.ProfileUsage.STAGE_SUCCESS, job.ProfileUsage.STAGE_FAIL} and e[2] == stage_no]
    assert len(entries) == 2
    monkeypatch.setattr(job, "ENTRIES", entries)
    stored = {}
    monkeypatch.setattr(s3, "exists", lambda key: key in stored)
    def put(*, key, content, content_type):
        assert content_type == "video/mp4"
        assert hashlib.md5(content).hexdigest() == key.split("/")[-2]
        stored[key] = len(content)
        return key
    monkeypatch.setattr(s3, "put_bytes", put)
    for _ in range(2):
        assert job.main([]) == 0
    rows = _rows(migration_db, "SELECT cm.usage_type,cm.character_stage_id,f.key,m.media_type,f.size_byte FROM character_media cm JOIN file_store f ON f.media_id=cm.media_id JOIN media m ON m.id=cm.media_id WHERE cm.character_id=42")
    expected = {usage: f"api-svc/characters/42/profile/{folder.rsplit('-',1)[1]}/original.mp4" for _,usage,_,folder in entries}
    assert len(rows) == 2
    assert {r["usage_type"]:r["key"] for r in rows} == expected
    assert all(r["character_stage_id"]==420 + stage_no and r["media_type"]=="video" and r["size_byte"]==stored[r["key"]] for r in rows)
    assert len(stored) == 2
