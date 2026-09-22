import psycopg

from scripts import load_content_media, seed
from tests.migrations.conftest import _upgrade


def test_content_media_loader_inserts_shorts_and_gallery_atomically(
    migration_db, monkeypatch
):
    _upgrade("head")
    assert seed.cmd_load(seed.DEFAULT_PATH, replace=False, dry_run=False) == 0
    monkeypatch.setattr(load_content_media, "_upload_assets", lambda *_args, **_kwargs: None)

    assert load_content_media.main([]) == 0

    with psycopg.connect(migration_db) as db:
        row = db.execute(
            """
            SELECT m.media_type, original.size_byte, thumb.size_byte,
                   s.character_id, g.character_id
              FROM media m
              JOIN file_store original
                ON original.media_id = m.id AND original.variant_type = 'original'
              JOIN file_store thumb
                ON thumb.media_id = m.id AND thumb.variant_type = 'thumb'
              JOIN shorts s ON s.media_id = m.id
              JOIN gallery_media gm ON gm.media_id = m.id
              JOIN gallery g ON g.id = gm.gallery_id
             WHERE original.key = %s
            """,
            (load_content_media.ENTRIES[0]["original_key"],),
        ).fetchone()

    assert row == ("video", 5839667, 41033, 8, 8)
