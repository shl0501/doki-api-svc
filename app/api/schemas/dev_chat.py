from pydantic import BaseModel, ConfigDict, Field, field_validator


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

    @field_validator("user_message", "client_message_id", "tts_client_id", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value
