from typing import Optional

from pydantic import BaseModel

from app.api.schemas.shorts import LikeResponse  # 재사용

__all__ = ["GalleryItem", "GalleryListResponse", "LikeResponse"]


class GalleryItem(BaseModel):
    id: int
    caption: Optional[str]
    media_ids: list[int]
    # 클라이언트가 바로 그릴 수 있게 URL도 함께 준다(content_order 순).
    media_urls: list[str] = []
    # media_urls 와 같은 순서의 타입("image" | "video"). 게시글에 사진과 영상이 섞이는데
    # 이게 없으면 클라이언트가 전부 이미지로 그려서 영상이 빈칸으로 남는다.
    media_types: list[str] = []
    like_count: int
    liked: bool


class GalleryListResponse(BaseModel):
    items: list[GalleryItem]
    next_cursor: Optional[str] = None
