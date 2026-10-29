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
    #: 이 예약이 요청한 기기로 울릴 수 있는가. 예약은 계정에 하나지만 받을 수 있는지는 기기
    #: 플랫폼마다 다르다(안드로이드에서 건 성인 캐릭터 예약은 iPhone 으로 울리지 않는다).
    #: false 면 앱은 이 기기에 알람을 걸지 않는다.
    available_on_device: bool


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


class DeviceAlarm(BaseModel):
    model_config = ConfigDict(extra="forbid")
    character_id: int = Field(gt=0, strict=True)
    #: 앱이 알람을 맞춘 기준이 된 서버 예약 버전(`MorningCallResponse.revision`).
    revision: int = Field(gt=0, strict=True)


class DeviceAlarmsRequest(BaseModel):
    """이 기기(푸시 토큰)가 기기 알람으로 울리는 모닝콜 목록.

    `alarms` 가 null 이면 이 기기는 기기 알람을 쓰지 않는다(권한 거부 등) — 소리 푸시를 받는다.
    빈 목록이면 알람은 쓰지만 걸린 모닝콜이 없다.
    """

    model_config = ConfigDict(extra="forbid")
    token: str = Field(min_length=1, max_length=512)
    alarms: list[DeviceAlarm] | None = Field(default=None, max_length=100)


class DeviceAlarmsResponse(BaseModel):
    #: 소리 없이 보낼 예약 수. 서버에 없거나 꺼진 예약은 빠진다.
    quiet_schedules: int
