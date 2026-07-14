from typing import Optional

from pydantic import BaseModel, Field


class AdminLoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class AdminTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class ImageItem(BaseModel):
    key: str
    url: str
    size: int = 0
    last_modified: Optional[str] = None


class ImageListResponse(BaseModel):
    items: list[ImageItem]
    count: int


class ImageUploadResponse(BaseModel):
    key: str
    url: str


class DeleteResponse(BaseModel):
    deleted: bool
    key: str
