from typing import Optional

from pydantic import BaseModel


class CallVideoClip(BaseModel):
    url: str
    description: Optional[str] = None
    emotion: Optional[str] = None
    # speaking 전용: 시작 무드(mood_from → emotion 전환)
    mood_from: Optional[str] = None
    triggers: list[str] = []


class CallVideosResponse(BaseModel):
    """통화 재생용 영상. idle은 무드별 풀, speaking·reaction은 목록."""

    character_id: int
    # 무드(emotion) → idle 영상 목록. 클라는 현재 무드 풀을 이어서 루프.
    idle: dict[str, list[CallVideoClip]] = {}
    speaking: list[CallVideoClip] = []
    reaction: list[CallVideoClip] = []
