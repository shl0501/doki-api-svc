from typing import Optional

from pydantic import BaseModel, Field


class AdminLoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class AdminTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class MediaVariant(BaseModel):
    variant: str
    url: str
    size: int = 0


class MediaAsset(BaseModel):
    character_id: int
    category: str
    asset_id: str
    url: str
    variants: list[MediaVariant] = []
    last_modified: Optional[str] = None
    # 카탈로그(reactions·chat·calls) 미디어에서만 채워진다.
    description: Optional[str] = None
    triggers: list[str] = []
    emotion: Optional[str] = None
    intent: Optional[str] = None
    # profile 등 character_media 연동 미디어의 순서
    content_order: Optional[int] = None


class MediaListResponse(BaseModel):
    items: list[MediaAsset]
    count: int


class MediaUploadResponse(BaseModel):
    character_id: int
    category: str
    asset_id: str
    key: str
    url: str
    # 카탈로그 미디어면 character_video 행이 함께 생성된다.
    video_id: Optional[int] = None
    description: Optional[str] = None
    triggers: list[str] = []
    # profile 등 character_media 연동이면 순서
    content_order: Optional[int] = None


class DeleteResponse(BaseModel):
    deleted: bool
    asset_id: str
    removed: int = 0


class UpdateVideoRequest(BaseModel):
    """카탈로그 미디어(character_video)의 설명·트리거·감정 수정. 보낸 값으로 전체 대체."""
    description: Optional[str] = Field(default=None, max_length=2000)
    triggers: list[str] = []
    emotion: Optional[str] = Field(default=None, max_length=50)
