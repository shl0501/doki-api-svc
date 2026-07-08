from typing import Optional

from pydantic import BaseModel


class ShortsItem(BaseModel):
    id: int
    character_id: int
    character_name: Optional[str]
    handle: Optional[str]
    caption: Optional[str]
    sound: Optional[str]
    media_id: int
    like_count: int
    comment_count: int
    liked: bool


class ShortsListResponse(BaseModel):
    shorts: list[ShortsItem]
    next_cursor: Optional[str] = None


class LikeResponse(BaseModel):
    liked: bool
    like_count: int
