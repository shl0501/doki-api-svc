from typing import Optional

from pydantic import BaseModel


class ShortsItem(BaseModel):
    id: int
    character_id: int
    character_name: Optional[str]
    handle: Optional[str]
    # 하단 작성자 아바타용. 없으면 클라이언트가 기본 아트로 떨어진다.
    profile_photo_url: Optional[str] = None
    caption: Optional[str]
    sound: Optional[str]
    media_id: int
    # 재생 URL. media_id만으로는 클라이언트가 파일 위치를 알 수 없어 재생이 되지 않는다.
    video_url: Optional[str] = None
    like_count: int
    comment_count: int
    liked: bool


class ShortsCreateResponse(BaseModel):
    id: int
    character_id: int
    media_id: int
    caption: Optional[str] = None
    sound: Optional[str] = None
    video_url: Optional[str] = None


class ShortsListResponse(BaseModel):
    shorts: list[ShortsItem]
    next_cursor: Optional[str] = None


class LikeResponse(BaseModel):
    liked: bool
    like_count: int
