from datetime import datetime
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
    # 목록·그리드용 정지 이미지. 없으면 클라이언트가 영상 첫 프레임으로 떨어진다.
    thumbnail_url: Optional[str] = None
    # 화질 변형 {이름: URL}. 회선에 따라 클라이언트가 고른다.
    variants: dict[str, str] = {}
    like_count: int
    comment_count: int
    liked: bool
    # 올린 시각. 프로필에서 게시글과 숏츠를 한 줄로 섞어 세우는 데 쓴다.
    created_at: Optional[datetime] = None


class ShortsCreateResponse(BaseModel):
    id: int
    character_id: int
    media_id: int
    caption: Optional[str] = None
    sound: Optional[str] = None
    video_url: Optional[str] = None
    thumbnail_url: Optional[str] = None


class ShortsListResponse(BaseModel):
    shorts: list[ShortsItem]
    next_cursor: Optional[str] = None


class LikeResponse(BaseModel):
    liked: bool
    like_count: int
