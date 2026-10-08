"""쇼츠에 뜨는 것과 갤러리에 뜨는 것은 같은 콘텐츠다 — 적재 목록이 그 규칙을 지키는가."""

import pytest

from scripts import load_content_media


def test_every_entry_goes_to_both_shorts_and_gallery():
    for entry in load_content_media.ENTRIES:
        load_content_media._require_both_placements(entry)


@pytest.mark.parametrize("placement", [{"shorts": True, "gallery": False}, {"shorts": False, "gallery": True}])
def test_one_sided_entry_is_refused_before_anything_is_uploaded(monkeypatch, placement):
    entry = {**load_content_media.ENTRIES[0], **placement}
    monkeypatch.setattr(load_content_media, "ENTRIES", [entry])
    uploaded = []
    monkeypatch.setattr(load_content_media.placement, "upload_asset", lambda *a, **k: uploaded.append(a))

    with pytest.raises(RuntimeError, match="both shorts and gallery"):
        load_content_media.main(["--dry-run"])
    assert uploaded == []


def test_unknown_rating_is_refused():
    entry = {**load_content_media.ENTRIES[0], "audience_rating": "19"}
    with pytest.raises(RuntimeError, match="audience_rating"):
        load_content_media._require_both_placements(entry)
