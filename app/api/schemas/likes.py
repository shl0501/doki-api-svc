from typing import Optional

from pydantic import BaseModel

__all__ = [
    "LikedShortsItem",
    "LikedShortsListResponse",
    "LikedGalleryMedia",
    "LikedGalleryListResponse",
]


class LikedShortsItem(BaseModel):
    id: int
    character_id: int
    character_name: Optional[str] = None
    caption: Optional[str] = None
    # 목록용 축소본. 없으면 클라이언트가 빈 칸으로 둔다.
    thumb_url: Optional[str] = None


class LikedShortsListResponse(BaseModel):
    items: list[LikedShortsItem]


class LikedGalleryMedia(BaseModel):
    """좋아요한 게시글에 들어 있던 미디어 한 장.

    게시글 단위가 아니라 미디어 단위로 편다 — MY 탭은 "내가 좋아한 사진·영상"을
    훑는 자리라, 캡션이나 묶음 구조가 필요 없다.
    """

    gallery_id: int
    character_id: int
    is_video: bool = False
    # 목록용 축소본
    thumb_url: Optional[str] = None
    # 크게 볼 때 쓸 주소(사진은 large, 영상은 원본)
    url: Optional[str] = None


class LikedGalleryListResponse(BaseModel):
    items: list[LikedGalleryMedia]
