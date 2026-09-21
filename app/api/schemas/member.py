from datetime import date
from typing import Optional

from pydantic import BaseModel, Field


class MeResponse(BaseModel):
    id: int
    email: Optional[str]
    nickname: Optional[str]
    credit_balance: int
    following_count: int
    birth_date: Optional[str] = None
    gender: Optional[str] = None
    preferred_locale: Optional[str] = None


class PreferencesUpdateRequest(BaseModel):
    preferred_locale: str = Field(pattern="^(ko-KR|en-US)$")


class PreferencesResponse(BaseModel):
    preferred_locale: str


class ProfileUpdateRequest(BaseModel):
    """가입 직후 프로필 입력. 닉네임이 채워져야 앱이 이 화면을 그만 띄운다."""

    nickname: str = Field(min_length=1, max_length=20)
    birth_date: date
    #: male / female / none — 선택 안 함도 값이다(안 물어본 것과 구분).
    gender: str = Field(pattern="^(male|female|none)$")
