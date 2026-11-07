"""간호사 등록과 사용자 지정 대표 사진을 실제 PostgreSQL 적재 경로에서 확인한다."""
from hashlib import md5
from uuid import NAMESPACE_URL, uuid5

import psycopg
from sqlalchemy import create_engine

from app.config import get_settings
from app.services.storage import s3
from scripts import load_character_media
from scripts.load_stage_intro_panels import apply_profile_cards, load_profile_cards
from tests.migrations.conftest import _downgrade, _rows, _upgrade

BEFORE = "132_story_image_media"
REVISION = "133_register_yoon_seorin"
HANDLE = "yoon-seorin"
PHOTO_MD5 = "e663a82e133b3cb8143208ac6dd505d5"


def test_empty_database_preserves_seed_ids(migration_db):
    _upgrade(REVISION)
    assert _rows(migration_db, "SELECT id FROM character") == []


def test_profile_photo_and_registration_are_repeatable(migration_db, monkeypatch):
    _upgrade(BEFORE)
    with psycopg.connect(migration_db) as conn:
        conn.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (990,'기존 캐릭터','existing-character',gen_random_uuid())")
        conn.execute("INSERT INTO character_stage(id,character_id,stage_no,stage_uid,mode,entry_relationship_stage,turn_limit) VALUES (990,990,1,gen_random_uuid(),'MISSION','STRANGER',10)")
    _upgrade(REVISION)
    character = _rows(migration_db, "SELECT id,character_uid,name,job,age,height,voice_id,is_active,chat_enabled,call_enabled FROM character WHERE handle='yoon-seorin'")[0]
    assert character["id"] > 990
    assert str(character["character_uid"]) == str(uuid5(NAMESPACE_URL, f"https://dokilabs.com/characters/{HANDLE}"))
    assert (character["name"], character["job"], character["age"], character["height"]) == ("윤서린", "정형외과 외래 간호사", "27", "166cm")
    assert character["voice_id"] is None
    assert all(character[k] is False for k in ("is_active", "chat_enabled", "call_enabled"))
    stages = _rows(migration_db, f'SELECT stage_no,stage_uid FROM character_stage WHERE character_id={character["id"]} ORDER BY stage_no')
    assert [s["stage_no"] for s in stages] == [1, 2, 3]
    assert [str(s["stage_uid"]) for s in stages] == [str(uuid5(NAMESPACE_URL, f"https://dokilabs.com/characters/{HANDLE}/stages/{i}")) for i in (1, 2, 3)]

    # 이미 편집된 캐릭터를 재등록으로 덮지 않는다.
    with psycopg.connect(migration_db) as conn:
        conn.execute("UPDATE character SET tagline='편집한 소개' WHERE handle='yoon-seorin'")
    _downgrade(BEFORE)
    _upgrade(REVISION)
    assert _rows(migration_db, "SELECT tagline FROM character WHERE handle='yoon-seorin'") == [{"tagline": "편집한 소개"}]
    assert _rows(migration_db, "SELECT name FROM character WHERE id=990") == [{"name": "기존 캐릭터"}]

    # 카드 적재 잡은 배포 때 head 까지 올린 뒤 돈다(카드의 tags 칸은 134 가 만든다).
    _upgrade("134_profile_card_tags")
    # 번역 카드(en·ja·hi·es)는 2026-10-22 에 생겼다. 이 테스트는 한국어 카드 한 줄의 적재만 본다.
    cards = [c for c in load_profile_cards() if c["character_handle"] == HANDLE and c.get("locale", "ko") == "ko"]
    engine = create_engine(get_settings().database_url_sync)
    try:
        for _ in range(2):
            with engine.begin() as conn:
                assert apply_profile_cards(conn, cards) == 1
    finally:
        engine.dispose()
    card = _rows(migration_db, f'SELECT mbti,tmi_items,tags FROM character_profile_card WHERE character_id={character["id"]}')[0]
    assert card["mbti"] == "ISFJ"
    assert card["tags"] == ["간호사", "사진산책", "소금빵러버", "다정다감"]
    assert len(card["tmi_items"]) == 11

    uploads = []
    monkeypatch.setattr(s3, "put_bytes", lambda _client, **kw: uploads.append(kw))
    for _ in range(2):
        assert load_character_media.main([]) == 0
    # 대표 사진 1장 + 단계 사진 3장 + 1·2·3단계 미리보기 영상 3편 + 성공·실패 영상 6편(영상은 각 original·standard).
    # 탐색 대표 영상은 1단계 미리보기와 같은 파일이라 다시 올리지 않는다. 두 번 돌려도 다시 올리지 않는다.
    assert len(uploads) == 22
    assert sorted(u["content_type"] for u in uploads) == ["image/png"] * 4 + ["video/mp4"] * 18
    previews = _rows(migration_db, f"SELECT cm.usage_type FROM character_media cm WHERE cm.character_id={character['id']} AND cm.usage_type='stage_preview'")
    assert len(previews) == 3
    outcomes = _rows(migration_db, f"SELECT cm.usage_type FROM character_media cm WHERE cm.character_id={character['id']} AND cm.usage_type IN ('stage_success','stage_fail')")
    assert len(outcomes) == 6
    photos = _rows(migration_db, f"SELECT cm.usage_type FROM character_media cm WHERE cm.character_id={character['id']} AND cm.usage_type='stage_photo'")
    assert len(photos) == 3
    uploads = [u for u in uploads if u["content_type"] == "image/png" and md5(u["content"]).hexdigest() == PHOTO_MD5]
    assert len(uploads) == 1
    assert md5(uploads[0]["content"]).hexdigest() == PHOTO_MD5
    assert uploads[0]["key"].startswith(f'api-svc/public/characters/{character["id"]}/')
    rows = _rows(migration_db, f"SELECT cm.usage_type,cm.character_stage_id,m.media_type,f.key,f.source_ref,f.size_byte FROM character_media cm JOIN media m ON m.id=cm.media_id JOIN file_store f ON f.media_id=m.id WHERE cm.character_id={character['id']} AND cm.usage_type='profile_photo'")
    assert len(rows) == 1
    assert rows[0]["usage_type"] == "profile_photo"
    assert rows[0]["character_stage_id"] is None
    assert rows[0]["media_type"] == "image"
    assert rows[0]["key"] == uploads[0]["key"]
    assert rows[0]["source_ref"].endswith(f"/profile/{PHOTO_MD5}/original.png#profile_photo")
    assert rows[0]["size_byte"] == len(uploads[0]["content"])
