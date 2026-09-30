from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator


class MorningCallRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hour: int = Field(ge=0, le=23, strict=True)
    minute: int = Field(ge=0, le=59, strict=True)
    timezone: str = Field(min_length=1, max_length=64)
    weekdays: list[int] = Field(min_length=1, max_length=7)
    enabled: bool = True

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value):
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("unknown IANA timezone") from None
        return value

    @field_validator("weekdays", mode="before")
    @classmethod
    def valid_weekdays(cls, value):
        if not isinstance(value, list) or any(
            type(day) is not int or not 0 <= day <= 6 for day in value
        ):
            raise ValueError("weekdays must be integers 0 (Monday) through 6 (Sunday)")
        if len(set(value)) != len(value):
            raise ValueError("duplicate weekday")
        return sorted(value)


class MorningCallResponse(MorningCallRequest):
    id: int
    character_id: int
    revision: int
    next_fire_at: datetime | None


class MorningCallListResponse(BaseModel):
    schedules: list[MorningCallResponse]


class MorningCallOccurrenceResponse(BaseModel):
    id: int
    character_id: int
    scheduled_at: datetime
    expires_at: datetime
    status: str
    call_id: int | None
    received_at: datetime | None
    accepted_at: datetime | None
