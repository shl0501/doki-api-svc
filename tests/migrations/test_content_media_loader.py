import psycopg

from app.services.storage import keys, s3
from scripts import load_content_media
from tests.migrations.conftest import _rows, _upgrade


def test_content_media_loader_inserts_shorts_and_gallery_atomically(
    migration_db, monkeypatch
):
    _upgrade("head")
    # 아직 아무것도 등록되지 않은 환경. 시드 번들을 넣지 않는다 — 번들은 dev 에서 뽑은 스냅샷이라
    # 이 잡이 이미 넣은 행을 싣고 있고, 그러면 잡은 할 일이 없다. 잡이 기대는 것은 캐릭터뿐이다.
    with psycopg.connect(migration_db) as db:
        for character_id in sorted({e["character_id"] for e in load_content_media.ENTRIES}):
            db.execute(
                "INSERT INTO character(id,name,handle,character_uid) "
                "VALUES (%s,%s,%s,gen_random_uuid())",
                (character_id, f"캐릭터 {character_id}", f"character-{character_id}"),
            )
    uploaded: dict[str, str] = {}
    monkeypatch.setattr(
        s3, "put_bytes",
        lambda _client, *, key, content, content_type: uploaded.__setitem__(key, content_type),
    )
    entry = load_content_media.ENTRIES[0]

    assert load_content_media.main(["--dry-run"]) == 0
    assert uploaded == {}
    assert load_content_media.main([]) == 0

    with psycopg.connect(migration_db) as db:
        row = db.execute(
            """
            SELECT m.media_type, original.size_byte, thumb.size_byte,
                   s.character_id, g.character_id,
                   original.key, thumb.key, thumb.source_ref
              FROM media m
              JOIN file_store original
                ON original.media_id = m.id AND original.variant_type = 'original'
              JOIN file_store thumb
                ON thumb.media_id = m.id AND thumb.variant_type = 'thumb'
              JOIN shorts s ON s.media_id = m.id
              JOIN gallery_media gm ON gm.media_id = m.id
              JOIN gallery g ON g.id = gm.gallery_id
             WHERE original.source_ref = %s
            """,
            (entry["original_ref"],),
        ).fetchone()

    assert row[:5] == ("video", 5839667, 41033, 8, 8)
    original_key, thumb_key, thumb_ref = row[5:]
    assert thumb_ref == entry["thumb_ref"]
    # 원본과 썸네일은 보호 등급의 무작위 자산 하나에 함께 있다. 내용 해시는 자리에 없다.
    original, thumb = keys.asset_of(original_key), keys.asset_of(thumb_key)
    assert original is not None and original == thumb
    assert (original.access, original.character_id) == (keys.PROTECTED, 8)
    assert load_content_media._digest(entry) not in original_key
    assert uploaded[original_key] == "video/mp4" and uploaded[thumb_key] == "image/jpeg"
    # 흐린 사본을 빼면 항목마다 원본·썸네일 둘씩만 올라갔다
    assert sum("/public/" not in key for key in uploaded) == 2 * len(load_content_media.ENTRIES)

    # 다시 돌리면 올리지도 넣지도 않는다
    before = _rows(migration_db, "SELECT count(*) AS n FROM file_store")[0]["n"]
    uploaded.clear()
    assert load_content_media.main([]) == 0
    assert uploaded == {}
    assert _rows(migration_db, "SELECT count(*) AS n FROM file_store")[0]["n"] == before
