from datetime import datetime
from typing import Optional

from pydantic import BaseModel, field_validator


class ConversationRow(BaseModel):
    character_id: int
    character_name: Optional[str]
    handle: Optional[str]
    preview: Optional[str]
    last_message_at: Optional[datetime]
    urgent: bool


class ConversationListResponse(BaseModel):
    conversations: list[ConversationRow]


class MessageItem(BaseModel):
    id: int
    role: Optional[str]
    message_type: Optional[str]
    content: Optional[str]
    call_id: Optional[int]
    created_at: datetime


class MessageListResponse(BaseModel):
    messages: list[MessageItem]
    next_cursor: Optional[str] = None


class CallResponse(BaseModel):
    call_id: int
    status: str
    started_at: datetime
    ended_at: Optional[datetime] = None


class SendMessageRequest(BaseModel):
    message: str

    @field_validator("message")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("message must not be blank")
        return value


class ReplyItem(BaseModel):
    message_id: int
    reply: str


class SendMessageResponse(BaseModel):
    replies: list[ReplyItem]
    room_id: int
    model: str
    # 미디어 키 계약 예약 (스펙 §4) — v1은 항상 빈 문자열, 클라이언트는 빈 값이면 재생 스킵
    audio_media_key: str = ""
    video_media_key: str = ""
