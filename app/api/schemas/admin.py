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


class MediaListResponse(BaseModel):
    items: list[MediaAsset]
    count: int


class MediaUploadResponse(BaseModel):
    character_id: int
    category: str
    asset_id: str
    key: str
    url: str


class DeleteResponse(BaseModel):
    deleted: bool
    asset_id: str
    removed: int = 0
