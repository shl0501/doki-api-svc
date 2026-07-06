from datetime import datetime

from pydantic import BaseModel


class FileItem(BaseModel):
    variant_type: str | None = None
    key: str | None = None
    width: int | None = None
    height: int | None = None


class MediaItem(BaseModel):
    media_id: int
    media_type: str
    content_order: int | None = None
    files: list[FileItem]


class PostItem(BaseModel):
    id: int
    character_id: int
    character_name: str | None
    content: str | None
    type: str | None
    visibility: str | None
    likes: int | None
    liked: bool
    created_at: datetime
    media: list[MediaItem]


class PostListResponse(BaseModel):
    items: list[PostItem]
    next_cursor: str | None
