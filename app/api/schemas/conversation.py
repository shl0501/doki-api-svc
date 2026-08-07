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


class ChatPhoto(BaseModel):
    """캐릭터가 채팅에 보낸 사진.

    url 은 잠금과 무관하게 항상 채워진다. locked=true 면 클라이언트가 가림 처리(모자이크·
    블러)를 하고 해금 버튼을 띄운다. 해금은
    POST /characters/{id}/photos/{photo_id}/unlock 로 한다.

    주의: 잠긴 사진도 원본 URL 이 나가므로 유료 경계가 클라이언트에만 있다.
    네트워크 프록시로는 원본 열람이 가능하다.
    """

    message_id: int
    photo_id: int
    url: Optional[str] = None
    title: Optional[str] = None
    locked: bool = False
    unlock_cost: Optional[int] = None


class MessageItem(BaseModel):
    id: int
    role: Optional[str]
    message_type: Optional[str]
    content: Optional[str]
    call_id: Optional[int]
    created_at: datetime
    # message_type='photo' 인 행에만 채워진다. 잠금 여부는 조회 시점 기준으로 다시 판정한다.
    photo: Optional[ChatPhoto] = None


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
    # 이번 턴에 캐릭터가 보낸 사진. 없으면 null 이고 클라이언트는 표시를 스킵한다.
    photo: ChatPhoto | None = None
