import copy
import json
from pathlib import Path

from scripts.seed import (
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

    assert apply_dev_media_review(bundle, cdn_base_url="https://cdn.dokilabs.com") is bundle
    assert bundle == before


def test_dev_seed_removes_reviewed_gallery_and_linked_shorts():
    bundle = apply_dev_media_review(
        _bundle(), cdn_base_url="https://cdn.dev.dokilabs.com"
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
        _bundle(), cdn_base_url="https://cdn.dev.dokilabs.com"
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
    assert media_to_gallery[1047] == 134
    assert media_to_gallery[1167] == 151
    assert media_to_gallery[1185] == 155

