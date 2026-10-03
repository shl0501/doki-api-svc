"""dev 콘텐츠 정리(104)와 영상 숏츠·게시물 맞춤(105). PostgreSQL 에서만 돈다."""

import psycopg
import pytest

from tests.migrations.conftest import _rows, _upgrade

BASE = "103_paid_credit_expiry"
REMOVAL = "104_dev_content_review_20261004"
PARITY = "105_dev_video_parity"


@pytest.fixture
def dev_env(monkeypatch):
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.dev.dokilabs.com")


def _seed(url: str) -> None:
    """
    미디어:
      1047 사진  — 게시물 134 에만 (104 가 지운다)
      1115 사진  — 게시물 57 + 숏츠 85 (104 가 둘 다 지운다)
      2001 영상  — 숏츠 201 에만, 문구 있음, ADULT
      2002 영상  — 게시물 302 에만, 문구 있음
      2003 영상  — 숏츠 203(문구 "숏츠 문구") + 게시물 303(문구 없음)
      2004 영상  — 숏츠 204(문구 없음, ALL) + 게시물 304(문구 "게시물 문구", ADULT)
      2005 사진  — 게시물 305 에만 (105 는 사진을 건드리지 않는다)
    """
    with psycopg.connect(url, autocommit=True) as c:
        c.execute("INSERT INTO character (id, character_uid, name) VALUES (8, gen_random_uuid(), '지안')")
        for media_id, media_type in (
            (1047, "image"), (1115, "image"), (2001, "video"), (2002, "video"),
            (2003, "video"), (2004, "video"), (2005, "image"),
        ):
            c.execute("INSERT INTO media (id, media_type, status) VALUES (%s, %s, 'ready')", (media_id, media_type))
        for gallery_id, media_id, caption, rating in (
            (134, 1047, None, "ALL"), (57, 1115, None, "ALL"), (302, 2002, "게시물만", "ALL"),
            (303, 2003, None, "ALL"), (304, 2004, "게시물 문구", "ADULT"), (305, 2005, None, "ALL"),
        ):
            c.execute(
                "INSERT INTO gallery (id, character_id, caption, audience_rating, created_at) "
                "VALUES (%s, 8, %s, %s, '2026-08-17T00:00:00Z')",
                (gallery_id, caption, rating),
            )
            c.execute("INSERT INTO gallery_media (gallery_id, media_id, content_order) VALUES (%s, %s, 0)", (gallery_id, media_id))
        for shorts_id, media_id, caption, rating in (
            (85, 1115, "셔츠", "ALL"), (201, 2001, "숏츠만", "ADULT"),
            (203, 2003, "숏츠 문구", "ALL"), (204, 2004, None, "ALL"),
        ):
            c.execute(
                "INSERT INTO shorts (id, character_id, media_id, caption, audience_rating, created_at) "
                "VALUES (%s, 8, %s, %s, %s, '2026-08-29T00:00:00Z')",
                (shorts_id, media_id, caption, rating),
            )
        c.execute("SELECT setval(pg_get_serial_sequence('gallery', 'id'), 400)")
        c.execute("SELECT setval(pg_get_serial_sequence('shorts', 'id'), 400)")


def _pairs(url: str) -> dict[int, dict]:
    """media_id → 게시물·숏츠의 문구와 등급."""
    out: dict[int, dict] = {}
    for row in _rows(
        url,
        "SELECT gm.media_id, g.caption, g.audience_rating FROM gallery g "
        "JOIN gallery_media gm ON gm.gallery_id = g.id",
    ):
        out.setdefault(row["media_id"], {})["gallery"] = (row["caption"], row["audience_rating"])
    for row in _rows(url, "SELECT media_id, caption, audience_rating, sort_order, id FROM shorts"):
        out.setdefault(row["media_id"], {})["shorts"] = (row["caption"], row["audience_rating"])
        out[row["media_id"]]["shorts_meta"] = (row["id"], row["sort_order"])
    return out


def test_removal_takes_the_post_and_its_short_and_leaves_the_rest(migration_db, dev_env):
    _upgrade(BASE)
    _seed(migration_db)

    _upgrade(REMOVAL)

    assert [r["id"] for r in _rows(migration_db, "SELECT id FROM gallery ORDER BY id")] == [302, 303, 304, 305]
    assert [r["id"] for r in _rows(migration_db, "SELECT id FROM shorts ORDER BY id")] == [201, 203, 204]
    remaining = [r["id"] for r in _rows(migration_db, "SELECT id FROM media ORDER BY id")]
    assert 1047 not in remaining and 1115 not in remaining
    assert remaining == [2001, 2002, 2003, 2004, 2005]


def test_parity_puts_every_video_on_both_sides(migration_db, dev_env):
    _upgrade(REMOVAL)
    _seed(migration_db)

    _upgrade(PARITY)

    pairs = _pairs(migration_db)
    # 숏츠에만 있던 영상 → 게시물이 생긴다. 문구·등급을 그대로 옮긴다.
    assert pairs[2001]["gallery"] == ("숏츠만", "ADULT")
    # 게시물에만 있던 영상 → 숏츠가 생긴다. 오래된 영상이 피드 맨 앞에 서지 않게 맨 뒤 순서다.
    assert pairs[2002]["shorts"] == ("게시물만", "ALL")
    assert pairs[2002]["shorts_meta"][1] == -1
    # 양쪽에 있던 영상 — 문구는 숏츠 것으로.
    assert pairs[2003]["gallery"][0] == "숏츠 문구" == pairs[2003]["shorts"][0]
    # 숏츠에 문구가 없으면 게시물 것을 쓰고, 등급은 막는 쪽(ADULT)으로 맞춘다.
    assert pairs[2004]["shorts"] == ("게시물 문구", "ADULT")
    assert pairs[2004]["gallery"] == ("게시물 문구", "ADULT")
    # 사진은 건드리지 않는다.
    assert "shorts" not in pairs[2005]
    # 영상은 전부 양쪽에 있다.
    videos = [r["id"] for r in _rows(migration_db, "SELECT id FROM media WHERE media_type = 'video'")]
    assert all("gallery" in pairs[m] and "shorts" in pairs[m] for m in videos)


def test_parity_is_a_noop_outside_dev(migration_db, monkeypatch):
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.dokilabs.com")
    _upgrade(REMOVAL)
    _seed(migration_db)

    _upgrade(PARITY)

    pairs = _pairs(migration_db)
    assert "gallery" not in pairs[2001] and "shorts" not in pairs[2002]
    assert pairs[2003]["gallery"][0] is None


def test_removal_is_a_noop_outside_dev(migration_db, monkeypatch):
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.dokilabs.com")
    _upgrade(BASE)
    _seed(migration_db)

    _upgrade(REMOVAL)

    assert len(_rows(migration_db, "SELECT id FROM gallery")) == 6
    assert len(_rows(migration_db, "SELECT id FROM shorts")) == 4
