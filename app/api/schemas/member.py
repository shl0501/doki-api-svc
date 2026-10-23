import unicodedata
from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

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


# 닉네임 어디에 있어도 거부하는 범주 — 제어·서식(제로폭 공백 U+200B 등)·서로게이트·
# 사용 영역·미할당·줄 구분자. 화면에 안 보이거나 레이아웃을 깨는 글자다.
_NICKNAME_FORBIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})
# 결합자(ZWJ)는 Cf 지만 이모지 조합(👩‍💻)을 잇는 글자라 허용한다. 결합자만으로 된 이름은
# 아래 "보이는 기본 글자" 검사가 막는다.
_ZERO_WIDTH_JOINER = "\u200d"
# 범주는 문자(Lo·So)지만 빈칸으로 그려지는 글자 — "투명 닉네임"에 쓰인다.
_NICKNAME_BLANK_GLYPHS = frozenset({"\u115f", "\u1160", "\u3164", "\uffa0", "\u2800"})


def _normalize_nickname(value: object) -> object:
    """NFC 로 접고 앞뒤 공백을 뗀다. 길이 제한은 이 결과에 걸린다."""
    if not isinstance(value, str):
        return value
    return unicodedata.normalize("NFC", value).strip()


def _check_nickname_visible(value: str) -> str:
    for char in value:
        if char == _ZERO_WIDTH_JOINER:
            continue
        if unicodedata.category(char) in _NICKNAME_FORBIDDEN_CATEGORIES or char in _NICKNAME_BLANK_GLYPHS:
            raise ValueError("nickname contains invisible or control characters")
    # 결합 부호(Mn·Me)·결합자·공백만으로는 이름이 아니다 — 보이는 기본 글자가 하나는 있어야 한다.
    if not any(
        char != _ZERO_WIDTH_JOINER and not char.isspace() and not unicodedata.category(char).startswith("M")
        for char in value
    ):
        raise ValueError("nickname must contain a visible character")
    return value


class ProfileUpdateRequest(BaseModel):
    """가입 직후 프로필 입력. 닉네임이 채워져야 앱이 이 화면을 그만 띄운다.

    닉네임 정리(NFC·strip)와 검증은 여기 한 곳에서 한다 — 저장 쪽은 받은 값을 그대로 쓴다.
    """

    nickname: str = Field(min_length=1, max_length=20)
    birth_date: date
    #: male / female / none — 선택 안 함도 값이다(안 물어본 것과 구분).
    gender: str = Field(pattern="^(male|female|none)$")

    @field_validator("nickname", mode="before")
    @classmethod
    def normalize_nickname(cls, value: object) -> object:
        return _normalize_nickname(value)

    @field_validator("nickname")
    @classmethod
    def nickname_visible(cls, value: str) -> str:
        return _check_nickname_visible(value)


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
