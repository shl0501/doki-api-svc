"""대표 사진 잡 — 새 그림을 올려 등록하고, 대표 사진 자리가 없는 새 캐릭터에는 자리를 만든다."""

import psycopg

from tests.migrations.conftest import _rows, _upgrade

CHAERIN_KEY = "6ee7a3f6a8e01fec61f0e3f0ae245212"


def test_new_photo_is_uploaded_registered_and_linked(migration_db, monkeypatch):
    from app.services.storage import s3
    from scripts import set_profile_photos as job

    _upgrade("head")
    with psycopg.connect(migration_db) as c:
        # 서지안: 이미 있는 자산을 가리키는 기존 줄
        c.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (8,'서지안','seo-jian',gen_random_uuid())")
        c.execute("INSERT INTO media(id,media_type,status) VALUES (800,'image','ready'),(801,'image','ready')")
        c.execute("INSERT INTO file_store(media_id,variant_type,key,size_byte) VALUES "
                  "(800,'original','api-svc/characters/8/profile/old/original.png',1),"
                  "(801,'original','api-svc/characters/8/stage/1679276ff5b24399bc4684c17d0f8f76/original.png',1)")
        c.execute("INSERT INTO character_media(character_id,media_id,usage_type,content_order) VALUES (8,800,'profile_photo',0)")
        # 윤채린: 대표 사진 자리가 없다
        c.execute("INSERT INTO character(id,name,handle,character_uid,is_active) VALUES (9,'남규리','yoon-chaerin',gen_random_uuid(),false)")

    stored: dict[str, int] = {}
    monkeypatch.setattr(s3, "exists", lambda key: key in stored)
    monkeypatch.setattr(s3, "put_bytes", lambda *, key, content, content_type: stored.setdefault(key, len(content)) and key)

    for _ in range(2):  # 다시 돌려도 같다
        assert job.main([]) == 0

    key = f"api-svc/characters/9/profile/{CHAERIN_KEY}/original.png"
    # 예전 그림(77c295ba…)도 폴더에 남아 있어 함께 올라간다. 가리키는 것은 새 그림이다.
    assert key in stored
    linked = _rows(migration_db,
        "SELECT cm.character_id, cm.content_order, f.key FROM character_media cm "
        "JOIN file_store f ON f.media_id = cm.media_id AND f.variant_type='original' "
        "WHERE cm.usage_type='profile_photo' ORDER BY cm.character_id")
    assert linked == [
        {"character_id": 8, "content_order": 0, "key": "api-svc/characters/8/stage/1679276ff5b24399bc4684c17d0f8f76/original.png"},
        {"character_id": 9, "content_order": 0, "key": key},
    ]
    assert _rows(migration_db, f"SELECT count(*) AS n FROM file_store WHERE key = '{key}'")[0]["n"] == 1
