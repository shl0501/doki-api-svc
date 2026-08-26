from typing import Optional

from pydantic import BaseModel, Field


class PushTokenRequest(BaseModel):
    """앱이 FCM 에서 받은 토큰. 앱을 켤 때마다 보낸다."""

    token: str = Field(min_length=1, max_length=512)
    #: "ios" | "android". 안 주면 저장만 하고 구분하지 않는다.
    device_type: Optional[str] = Field(default=None, max_length=50)


class PushTokenResponse(BaseModel):
    registered: bool
