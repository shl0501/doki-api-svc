from typing import Optional

from pydantic import BaseModel

from app.api.schemas.shorts import LikeResponse  # 재사용

__all__ = ["GalleryItem", "GalleryListResponse", "LikeResponse"]


class GalleryItem(BaseModel):
    id: int
    caption: Optional[str]
    media_ids: list[int]
    like_count: int
    liked: bool


class GalleryListResponse(BaseModel):
    items: list[GalleryItem]
    next_cursor: Optional[str] = None
