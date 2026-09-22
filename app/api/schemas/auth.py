from typing import Optional

from pydantic import BaseModel, Field


class AppleAuthRequest(BaseModel):
    id_token: str = Field(min_length=10, max_length=8192)


class GoogleAuthRequest(BaseModel):
    id_token: str = Field(min_length=10, max_length=8192)


class KakaoAuthRequest(BaseModel):
    access_token: str = Field(min_length=1, max_length=8192)


class KakaoCodeAuthRequest(BaseModel):
    code: str = Field(min_length=1, max_length=2048)
    redirect_uri: str = Field(min_length=1, max_length=2048, pattern=r"^https?://")


class MemberResponse(BaseModel):
    id: int
    email: Optional[str]
    nickname: Optional[str]
    birth_date: Optional[str] = None
    gender: Optional[str] = None


class GoogleAuthResponse(BaseModel):
    access_token: str
    refresh_token: str
    is_new_user: bool
    member: MemberResponse


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=512)


class GuestRequest(BaseModel):
    device_id: Optional[str] = Field(default=None, max_length=255)
