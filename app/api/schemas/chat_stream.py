from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.chat_stream.observation import sanitize_observation


class ChatStreamRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    message: str = Field(min_length=1, max_length=4000)
    client_message_id: str = Field(min_length=1, max_length=128)
    stage: int | None = None
    tts_client_id: str | None = Field(default=None, min_length=1, max_length=128)
    #: 이번 발화 순간의 카메라 관찰(관찰 계약 v1). 검사를 통과한 것만 남고, 틀리면 None 이 된다.
    #:
    #: **참고용이고 남기지 않는다.** 턴 원장(user_message·fingerprint)·이력·로그에 넣지 않고
    #: chat-svc 로 넘기기만 한다. 같은 client_message_id 의 재시도가 다른 관찰을 실어도
    #: 같은 턴이다 — 그래서 fingerprint 에 들어가면 안 된다.
    observation: dict[str, Any] | None = None

    @field_validator("message", "client_message_id", "tts_client_id", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value

    @field_validator("observation", mode="before")
    @classmethod
    def sanitize(cls, value: object) -> dict[str, Any] | None:
        # 여기서는 절대 ValueError 를 내지 않는다 — 관찰이 틀렸다고 턴이 422 가 되면 안 된다.
        return sanitize_observation(value)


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
