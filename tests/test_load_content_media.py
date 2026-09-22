from pathlib import Path

import pytest

from app.services.storage import s3
from scripts import load_content_media


def _entry() -> dict:
    return {
        "original_key": "api-svc/characters/8/gallery/digest/original.mp4",
        "thumb_key": "api-svc/characters/8/shorts/digest/thumb.jpg",
        "size_byte": 5,
        "thumb_size_byte": 3,
    }


def test_upload_assets_puts_missing_objects_before_database_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    original = tmp_path / "original.mp4"
    thumb = tmp_path / "thumb.jpg"
    original.write_bytes(b"video")
    thumb.write_bytes(b"jpg")
    monkeypatch.setattr(load_content_media, "_asset_paths", lambda _entry: (original, thumb))
    monkeypatch.setattr(s3, "exists", lambda _key: False)
    uploaded: list[tuple[str, bytes, str]] = []
    monkeypatch.setattr(
        s3,
        "put_bytes",
        lambda *, key, content, content_type: uploaded.append(
            (key, content, content_type)
        ),
    )

    load_content_media._upload_assets(_entry(), dry_run=False)

    assert uploaded == [
        (
            "api-svc/characters/8/gallery/digest/original.mp4",
            b"video",
            "video/mp4",
        ),
        (
            "api-svc/characters/8/shorts/digest/thumb.jpg",
            b"jpg",
            "image/jpeg",
        ),
    ]


def test_upload_assets_refuses_incorrect_metadata_size(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    original = tmp_path / "original.mp4"
    thumb = tmp_path / "thumb.jpg"
    original.write_bytes(b"wrong!")
    thumb.write_bytes(b"jpg")
    monkeypatch.setattr(load_content_media, "_asset_paths", lambda _entry: (original, thumb))

    with pytest.raises(RuntimeError, match="asset size mismatch"):
        load_content_media._upload_assets(_entry(), dry_run=False)
