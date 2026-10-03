import copy
import json
from pathlib import Path

from scripts.seed import (
    DEV_CONTENT_REVIEW_LATE_REMOVED_MEDIA_IDS,
    DEV_MEDIA_REVIEW_REMOVED_GALLERY_IDS,
    DEV_MEDIA_REVIEW_REMOVED_MEDIA_IDS,
    DEV_MEDIA_REVIEW_REMOVED_SHORTS_IDS,
    apply_dev_media_review,
)


ROOT = Path(__file__).parents[1]


def _bundle() -> dict:
    return json.loads((ROOT / "data/seed/content.json").read_text())


def _column_values(bundle: dict, table: str, column: str) -> list:
    spec = bundle["tables"][table]
    index = spec["columns"].index(column)
    return [row[index] for row in spec["rows"]]


def test_prod_seed_keeps_reviewed_media_snapshot_unchanged():
    bundle = _bundle()
    before = copy.deepcopy(bundle)

    assert apply_dev_media_review(bundle, app_env="prod") is bundle
    assert bundle == before


def test_dev_seed_removes_reviewed_gallery_and_linked_shorts():
    bundle = apply_dev_media_review(
        _bundle(), app_env="dev"
    )

    assert DEV_MEDIA_REVIEW_REMOVED_MEDIA_IDS.isdisjoint(
        _column_values(bundle, "media", "id")
    )
    assert DEV_MEDIA_REVIEW_REMOVED_GALLERY_IDS.isdisjoint(
        _column_values(bundle, "gallery", "id")
    )
    assert DEV_MEDIA_REVIEW_REMOVED_SHORTS_IDS.isdisjoint(
        _column_values(bundle, "shorts", "id")
    )

    for spec in bundle["tables"].values():
        if "media_id" in spec["columns"]:
            index = spec["columns"].index("media_id")
            assert DEV_MEDIA_REVIEW_REMOVED_MEDIA_IDS.isdisjoint(
                row[index] for row in spec["rows"]
            )
        if "shorts_id" in spec["columns"]:
            index = spec["columns"].index("shorts_id")
            assert DEV_MEDIA_REVIEW_REMOVED_SHORTS_IDS.isdisjoint(
                row[index] for row in spec["rows"]
            )


def test_dev_seed_splits_every_gallery_to_one_media():
    bundle = apply_dev_media_review(
        _bundle(), app_env="dev"
    )
    spec = bundle["tables"]["gallery_media"]
    gallery_index = spec["columns"].index("gallery_id")
    media_index = spec["columns"].index("media_id")
    order_index = spec["columns"].index("content_order")

    counts: dict[int, int] = {}
    media_to_gallery: dict[int, int] = {}
    for row in spec["rows"]:
        counts[row[gallery_index]] = counts.get(row[gallery_index], 0) + 1
        media_to_gallery[row[media_index]] = row[gallery_index]
        assert row[order_index] == 0

    assert max(counts.values()) == 1
    # 1047 은 134번 게시물이었고 2026-10-04 검수로 내려갔다. 그 뒤 번호는 밀리지 않는다.
    assert 1047 not in media_to_gallery
    # 1167 은 151번 게시물이었고 같은 검수로 내려갔다.
    assert 1167 not in media_to_gallery
    assert media_to_gallery[1185] == 155


def _gallery_media_map(bundle: dict) -> dict[int, list[int]]:
    spec = bundle["tables"]["gallery_media"]
    gallery_index = spec["columns"].index("gallery_id")
    media_index = spec["columns"].index("media_id")
    mapping: dict[int, list[int]] = {}
    for row in spec["rows"]:
        mapping.setdefault(row[gallery_index], []).append(row[media_index])
    return mapping


def test_late_review_removes_posts_and_the_linked_short():
    """2026-10-04 검수분. 미디어·게시물·숏츠가 dev 번들에서 빠진다."""
    bundle = apply_dev_media_review(_bundle(), app_env="dev")

    late = DEV_CONTENT_REVIEW_LATE_REMOVED_MEDIA_IDS
    assert late.isdisjoint(_column_values(bundle, "media", "id"))
    for spec in bundle["tables"].values():
        if "media_id" in spec["columns"]:
            index = spec["columns"].index("media_id")
            assert late.isdisjoint(row[index] for row in spec["rows"])

    gallery_ids = set(_column_values(bundle, "gallery", "id"))
    # 운영자가 고른 게시물 번호. 이 번호가 dev 에 떠 있던 번호와 같아야 한다.
    assert gallery_ids.isdisjoint({22, 36, 39, 54, 57, 59, 62, 76, 80, 104, 134, 137, 139, 140, 141, 142, 144, 145, 146, 147, 149, 151})
    assert {83, 85, 86}.isdisjoint(_column_values(bundle, "shorts", "id"))
    # 미디어 없는 빈 게시물이 남으면 화면에 깨진 칸이 생긴다.
    assert gallery_ids == set(_gallery_media_map(bundle))


def test_late_review_keeps_every_other_post_number(monkeypatch):
    """남는 게시물의 번호와 미디어는 그대로여야 한다.

    분리 번호를 매기기 전에 빼면 뒤따르는 게시물의 id 가 전부 밀려, dev 에 이미 쌓인
    좋아요가 엉뚱한 게시물에 붙는다.
    """
    import scripts.seed as seed

    after = _gallery_media_map(apply_dev_media_review(_bundle(), app_env="dev"))
    monkeypatch.setattr(seed, "DEV_CONTENT_REVIEW_LATE_REMOVED_MEDIA_IDS", frozenset())
    before = _gallery_media_map(apply_dev_media_review(_bundle(), app_env="dev"))

    assert len(before) - len(after) == 22
    assert all(before[gallery_id] == media for gallery_id, media in after.items())
