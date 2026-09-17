from datetime import datetime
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
    # 그리드용 축소본. 상세(전체화면)는 media_urls 의 원본을 쓴다.
    thumb_urls: list[str] = []
    like_count: int
    liked: bool
    # 유료 컨텐츠 표시. 게시글 단위다(한 칸 전체가 유료거나 무료거나).
    is_paid: bool = False
    # 해금 값(크레딧). 무료면 null.
    unlock_cost: Optional[int] = None
    # 올린 시각. 프로필에서 게시글과 숏츠를 한 줄로 섞어 세우는 데 쓴다.
    created_at: Optional[datetime] = None


class GalleryListResponse(BaseModel):
    items: list[GalleryItem]
    next_cursor: Optional[str] = None
