"""캐릭터 영상 잡 — 영상 두 벌을 올리고, 대표 영상·단계 영상 자리를 만들거나 다시 가리킨다."""

import psycopg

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
