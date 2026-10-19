from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.models.member.ui_locale import UI_LOCALE_PATTERN
from app.models.member.content_locale import ContentLocale


class MeResponse(BaseModel):
    """content_locale is a compatibility projection of the account selection."""

    content_locale: ContentLocale
    id: int
    email: Optional[str]
    nickname: Optional[str]
    credit_balance: int
    following_count: int
    birth_date: Optional[str] = None
    gender: Optional[str] = None
    preferred_locale: Optional[str] = None


class PreferencesUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    preferred_locale: str = Field(pattern=UI_LOCALE_PATTERN)


class PreferencesResponse(BaseModel):
    preferred_locale: str


class ProfileUpdateRequest(BaseModel):
    """가입 직후 프로필 입력. 닉네임이 채워져야 앱이 이 화면을 그만 띄운다."""

    nickname: str = Field(min_length=1, max_length=20)
    birth_date: date
    #: male / female / none — 선택 안 함도 값이다(안 물어본 것과 구분).
    gender: str = Field(pattern="^(male|female|none)$")


class ContentPreferencesUpdateRequest(BaseModel):
    """Legacy one-field request selecting the account language."""

    model_config = ConfigDict(extra="forbid")

    content_locale: ContentLocale


AdultGate = Optional[Literal["identity", "self_declare", "blocked", "underage"]]


class AdultSelfDeclarationRequest(BaseModel):
    """해외 접속자의 "18세 이상입니까?" 답. 아니오(false)는 아무것도 기록하지 않는다."""

    model_config = ConfigDict(extra="forbid")

    is_adult: bool


class AdultSelfDeclarationResponse(BaseModel):
    #: 신고 뒤의 성인 잠금 안내. None 이면 성인 콘텐츠가 열렸다.
    adult_gate: AdultGate
    self_declared_at: Optional[datetime] = None
    country: Optional[str] = None
