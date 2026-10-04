"""숏츠·게시물 적재 — 유료 항목은 1편짜리 상품이 되고, 게시물은 "너에게만"으로 잠긴다."""

import psycopg

from tests.migrations.conftest import _rows, _upgrade


def test_paid_entries_become_products_and_free_ones_stay_free(migration_db, monkeypatch):
    from app.services.storage import s3
    from scripts import load_content_media as job

    _upgrade("head")
    with psycopg.connect(migration_db) as c:
        for cid, name in ((6, "한소민"), (8, "서지안")):
            c.execute(f"INSERT INTO character(id,name,character_uid) VALUES ({cid},'{name}',gen_random_uuid())")
    monkeypatch.setattr(s3, "exists", lambda key: True)  # 업로드는 이 테스트 밖이다
    for _ in range(2):
        assert job.main([]) == 0

    paid_entries = [e for e in job.ENTRIES if e.get("credit_price")]
    assert paid_entries, "유료 항목이 있어야 이 테스트가 뜻이 있다"
    shorts = _rows(migration_db, "SELECT id, access_tier, unlock_cost, audience_rating, caption FROM shorts ORDER BY id")
    assert len(shorts) == len(job.ENTRIES)
    assert sum(s["access_tier"] == "paid" for s in shorts) == len(paid_entries)
    assert all(s["unlock_cost"] == 10 for s in shorts if s["access_tier"] == "paid")
    products = _rows(migration_db,
        "SELECT p.code, p.product_type, p.credit_price, p.is_active, ps.is_primary_offer, s.access_tier "
        "FROM product p JOIN product_shorts ps ON ps.product_id = p.id JOIN shorts s ON s.id = ps.shorts_id")
    assert len(products) == len(paid_entries)
    assert all(p["product_type"] == "shorts" and p["credit_price"] == 10 and p["is_active"]
               and p["is_primary_offer"] and p["access_tier"] == "paid" for p in products)
    assert len({p["code"] for p in products}) == len(products)
    # 게시물도 같은 수, 같은 등급
    assert _rows(migration_db, "SELECT count(*) AS n FROM gallery")[0]["n"] == len(job.ENTRIES)
    assert _rows(migration_db, "SELECT count(*) AS n FROM gallery WHERE audience_rating='ADULT'")[0]["n"] == \
        sum(e.get("audience_rating") == "ADULT" for e in job.ENTRIES)
