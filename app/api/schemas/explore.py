from typing import Optional

from pydantic import BaseModel, Field


class ExploreCharacter(BaseModel):
    """탐색(스와이프) 카드 1장 = 캐릭터 + 탐색용 프로필 영상 + 신상 + 태그."""

    id: int
    name: Optional[str]
    handle: Optional[str]
    gender: Optional[str]
    age: Optional[str]
    job: Optional[str]
    height: Optional[str]
    description: Optional[str]
    hobby: Optional[str]
    likes: Optional[str]
    tmi: Optional[str]
    # 탐색용 프로필 영상(explore_video)의 CDN URL. 카드 배경에 재생.
    profile_video_url: Optional[str] = None
    # 기본 프로필 사진(profile_photo)의 CDN URL. 영상 로딩 전 포스터 등으로 사용 가능.
    profile_photo_url: Optional[str] = None
    # 프로필 영상에 걸린 추천 태그(media_tag).
    tags: list[str] = []


class ExploreResponse(BaseModel):
    characters: list[ExploreCharacter]
    next_cursor: Optional[str] = None


class SwipeRequest(BaseModel):
    """탐색 스와이프 기록. action: 'defer'(보류·다시 볼래요) | 'reject'(거부)."""

    action: str = Field(pattern="^(defer|reject)$")


class SwipeResponse(BaseModel):
    character_id: int
    action: str
