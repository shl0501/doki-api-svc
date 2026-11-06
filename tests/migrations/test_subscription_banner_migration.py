"""190 — 나라 칸을 더하고, 새 캐릭터 배너를 끄고, 나라별 월 구독 배너 여섯 줄을 넣는다. downgrade 는 되돌린다."""

import json

import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


def _banners(url):
    return _rows(url, "SELECT id, texts, link_type, is_active, countries, excluded_countries FROM home_banner ORDER BY sort_order, id")


def test_country_subscription_banners(migration_db) -> None:
    _upgrade("189_app_locales_affinity_copy")
    with psycopg.connect(migration_db) as conn:
        conn.execute(
            "INSERT INTO home_banner (id, texts, link_type, link_value, sort_order, is_active) VALUES "
            "(101, %s, 'character', '10', 0, true), (102, %s, 'url', 'https://dokilabs.com', 1, true)",
            (json.dumps({"ko": {"badge": "새 캐릭터", "title": "강하린이 왔어요"}}),
             json.dumps({"ko": {"badge": "공지", "title": "점검 안내"}})),
        )
    before = {r["id"]: r["is_active"] for r in _rows(migration_db, "SELECT id, is_active FROM home_banner")}
    _upgrade("190_subscription_banner")
    rows = _banners(migration_db)
    subscription = [r for r in rows if r["link_type"] == "subscription"]
    assert len(subscription) == 6
    assert subscription[0]["countries"] == ["KR"]
    assert subscription[0]["texts"]["ko"]["title"] == "매일 통화하는 사이, 월 구독으로"
    rest = subscription[-1]
    assert rest["countries"] is None and {"KR", "JP", "IN", "HK", "ES", "MX"} <= set(rest["excluded_countries"])
    assert all(set(r["texts"]) == {"ko", "en", "ja", "hi", "es", "yue"} for r in subscription)
    by_id = {r["id"]: r for r in rows}
    assert by_id[101]["is_active"] is False  # 새 캐릭터 배너는 끈다
    assert by_id[102]["is_active"] is True  # 다른 배너는 그대로
    assert all(not r["is_active"] for r in rows if (r["texts"].get("ko") or {}).get("badge") == "새 캐릭터")

    _downgrade("189_app_locales_affinity_copy")
    rows = _rows(migration_db, "SELECT id, link_type, is_active FROM home_banner ORDER BY id")
    assert {r["id"]: r["is_active"] for r in rows} == {**before, 101: True, 102: True}
