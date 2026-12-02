"""191 — 홈 칩 이름에 광둥어를 넣는다. 운영자가 적은 yue 는 두고, downgrade 는 넣은 값만 뺀다."""

import json

import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


def _labels(url):
    return {r["key"]: r["labels"] for r in _rows(url, "SELECT key, labels FROM character_category")}


def test_adds_yue_without_overwriting(migration_db) -> None:
    _upgrade("190_subscription_banner")
    with psycopg.connect(migration_db) as conn:
        conn.execute(
            "UPDATE character_category SET labels = labels || %s::jsonb WHERE key = 'other'",
            (json.dumps({"yue": "運營"}),),
        )
    _upgrade("191_category_labels_yue")
    labels = _labels(migration_db)
    assert labels["male"]["yue"] == "男" and labels["anime"]["yue"] == "動漫"
    assert labels["other"]["yue"] == "運營"  # 운영자 값은 그대로
    assert labels["male"]["ko"] == "남자"

    _downgrade("190_subscription_banner")
    labels = _labels(migration_db)
    assert "yue" not in labels["male"] and labels["other"]["yue"] == "運營"


def test_downgrade_leaves_a_category_it_did_not_label(migration_db) -> None:
    """운영자가 더한 카테고리(yue 없음)가 있어도 downgrade 가 멈추지 않는다."""
    _upgrade("191_category_labels_yue")
    with psycopg.connect(migration_db) as conn:
        conn.execute(
            "INSERT INTO character_category (key, labels) VALUES ('custom', %s::jsonb)",
            (json.dumps({"ko": "기타"}),),
        )
    _downgrade("190_subscription_banner")
    labels = _labels(migration_db)
    assert labels["custom"] == {"ko": "기타"}
    assert "yue" not in labels["male"]
