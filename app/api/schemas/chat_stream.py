from pydantic import BaseModel, ConfigDict, Field, field_validator


class ChatStreamRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    message: str = Field(min_length=1, max_length=4000)
    client_message_id: str = Field(min_length=1, max_length=128)
    stage: int | None = None
    tts_client_id: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("message", "client_message_id", "tts_client_id", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class OpeningStreamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    tts_client_id: str | None = Field(
        default=None, alias="ttsClientId", min_length=1, max_length=255
    )

    @field_validator("tts_client_id", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value
