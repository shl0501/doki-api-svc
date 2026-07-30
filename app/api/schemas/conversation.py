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


class PlaybackClip(BaseModel):
    clip_key: str
    url: str
    # speaking 전용: 역재생본. 정재생 T초 뒤 (길이-T) 지점부터 이어 재생해 되감는다.
    reverse_url: str | None = None
    title: str | None = None
    mood: str | None = None
    mood_from: str | None = None


class PlaybackPlanItem(BaseModel):
    """통화 화면 재생 계획 — reaction -> speaking -> followup 순으로 재생하고 idle 무드로 돌아간다."""

    mood: str
    reaction: PlaybackClip | None = None
    speaking: PlaybackClip | None = None
    followup: PlaybackClip | None = None


class SendMessageResponse(BaseModel):
    replies: list[ReplyItem]
    room_id: int
    model: str
    # 미디어 키 계약 예약 (스펙 §4) — v1은 항상 빈 문자열, 클라이언트는 빈 값이면 재생 스킵
    audio_media_key: str = ""
    video_media_key: str = ""
    # 통화 화면 재생 계획. 등록된 클립이 없으면 null 이고 클라이언트는 재생을 스킵한다.
    playback: PlaybackPlanItem | None = None
