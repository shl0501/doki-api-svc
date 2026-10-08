from pathlib import Path

import pytest

from scripts import load_content_media


def _entry() -> dict:
    return {
        "original_ref": "api-svc/characters/8/gallery/digest/original.mp4",
        "thumb_ref": "api-svc/characters/8/shorts/digest/thumb.jpg",
        "size_byte": 5,
        "thumb_size_byte": 3,
    }


def test_source_files_carry_the_source_refs_not_storage_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    original = tmp_path / "original.mp4"
    thumb = tmp_path / "thumb.jpg"
    original.write_bytes(b"video")
    thumb.write_bytes(b"jpg")
    monkeypatch.setattr(load_content_media, "_asset_paths", lambda _entry: (original, thumb))

    files = load_content_media._source_files(_entry())

    assert [(f.variant, f.ext, f.source_ref, f.content_type, f.read()) for f in files] == [
        ("original", "mp4", "api-svc/characters/8/gallery/digest/original.mp4", "video/mp4", b"video"),
        ("thumb", "jpg", "api-svc/characters/8/shorts/digest/thumb.jpg", "image/jpeg", b"jpg"),
    ]


def test_bundle_folder_and_product_code_come_from_the_source_ref():
    entry = _entry()
    assert load_content_media._digest(entry) == "digest"
    assert load_content_media._asset_paths(entry)[0].parts[-3:] == (
        "content_media_uploads", "digest", "original.mp4",
    )


def test_source_files_refuse_incorrect_metadata_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    original = tmp_path / "original.mp4"
    thumb = tmp_path / "thumb.jpg"
    original.write_bytes(b"wrong!")
    thumb.write_bytes(b"jpg")
    monkeypatch.setattr(load_content_media, "_asset_paths", lambda _entry: (original, thumb))

    with pytest.raises(RuntimeError, match="asset size mismatch"):
        load_content_media._source_files(_entry())
