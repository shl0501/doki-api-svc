from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.chat_stream.observation import sanitize_observation


class DevChatStreamRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    user_message: str = Field(alias="userMessage", min_length=1, max_length=4000)
    client_message_id: str = Field(
        alias="clientMessageId", min_length=1, max_length=128
    )
    tts_client_id: str | None = Field(
        default=None,
        alias="ttsClientId",
        min_length=1,
        max_length=128,
    )
    #: 카메라 관찰(관찰 계약 v1). 앱 스트림 턴과 같은 검사를 거쳐 그대로 넘긴다.
    observation: dict[str, Any] | None = None

    @field_validator("observation", mode="before")
    @classmethod
    def sanitize(cls, value: object) -> dict[str, Any] | None:
        return sanitize_observation(value)

    @field_validator("user_message", "client_message_id", "tts_client_id", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value
