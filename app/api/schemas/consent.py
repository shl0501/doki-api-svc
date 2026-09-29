from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.member.ui_locale import DEFAULT_UI_LOCALE


ConsentSource = Literal["ios", "android", "web"]
ActionConsentType = Literal["payment", "subscription", "identity_verification"]


class ConsentAcceptRequest(BaseModel):
    terms_version: int = Field(ge=1)
    marketing_opt_in: bool
    source: ConsentSource
    locale: str = Field(default=DEFAULT_UI_LOCALE, pattern=r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")
    jurisdiction: str = Field(default="KR", pattern=r"^[A-Z]{2,8}$")


class MarketingConsentUpdateRequest(BaseModel):
    marketing_opt_in: bool
    source: ConsentSource


class MemberConsentResponse(BaseModel):
    terms_version: int | None
    terms_locale: str | None
    terms_jurisdiction: str | None
    required_terms_agreed_at: datetime | None
    marketing_opt_in: bool
    marketing_updated_at: datetime | None


class ConsentResponse(BaseModel):
    current_version: int
    consent: MemberConsentResponse | None


class ActionConsentRequest(BaseModel):
    action: ActionConsentType
    request_id: str = Field(min_length=1, max_length=255)
    source: ConsentSource
    locale: str = Field(default=DEFAULT_UI_LOCALE, pattern=r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")
    jurisdiction: str = Field(default="KR", pattern=r"^[A-Z]{2,8}$")


class ActionConsentResponse(BaseModel):
    action: ActionConsentType
    request_id: str
    document_versions: dict[str, int]
    locale: str
    jurisdiction: str
    source: ConsentSource
    occurred_at: datetime
