"""갤러리 도메인의 업무 예외."""

from __future__ import annotations

from app.errors import NotFound


class GalleryNotFound(NotFound):
    code = "GALLERY_NOT_FOUND"
    default_message = "갤러리를 찾을 수 없습니다."
