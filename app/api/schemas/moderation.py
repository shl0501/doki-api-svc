from pydantic import BaseModel, Field

from app.models.moderation.content_report import ReportReason, ReportTargetType

__all__ = [
    "ReportRequest",
    "ReportResponse",
    "BlockedCharacter",
    "BlockListResponse",
]


class ReportRequest(BaseModel):
    target_type: ReportTargetType
    target_id: int
    reason: ReportReason
    detail: str | None = Field(default=None, max_length=2000)
    #: 대화 메시지 신고일 때 원문. 이력이 지워져도 검토할 수 있게 같이 받는다.
    snapshot: str | None = Field(default=None, max_length=4000)


class ReportResponse(BaseModel):
    id: int
    status: str


class BlockedCharacter(BaseModel):
    character_id: int
    name: str | None


class BlockListResponse(BaseModel):
    blocks: list[BlockedCharacter]
