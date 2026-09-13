from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


ConsentSource = Literal["ios", "android", "web"]


class ConsentAcceptRequest(BaseModel):
    terms_version: int = Field(ge=1)
    marketing_opt_in: bool
    source: ConsentSource


class MarketingConsentUpdateRequest(BaseModel):
    marketing_opt_in: bool
    source: ConsentSource


class MemberConsentResponse(BaseModel):
    terms_version: int | None
    required_terms_agreed_at: datetime | None
    marketing_opt_in: bool
    marketing_updated_at: datetime | None


class ConsentResponse(BaseModel):
    current_version: int
    consent: MemberConsentResponse | None
