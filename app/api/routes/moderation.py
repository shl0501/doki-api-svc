from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.db.session import get_db
from app.models.character.character import Character
from app.models.moderation.character_block import CharacterBlock
from app.models.moderation.content_report import ReportReason, ReportTargetType
from app.services import moderation

router = APIRouter(prefix="/api/v1", tags=["moderation"])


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


@router.post("/reports", response_model=ReportResponse, status_code=status.HTTP_201_CREATED)
async def create_report(
    body: ReportRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """부적절 콘텐츠 신고. 접수 즉시 admin 검토 큐(pending)에 쌓인다."""
    report = await moderation.create_report(
        db,
        member_id=member_id,
        target_type=body.target_type.value,
        target_id=body.target_id,
        reason=body.reason.value,
        detail=body.detail,
        snapshot=body.snapshot,
    )
    return ReportResponse(id=report.id, status=report.status)


@router.post("/characters/{character_id}/block", status_code=status.HTTP_204_NO_CONTENT)
async def block(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    exists = await db.scalar(select(Character.id).where(Character.id == character_id))
    if exists is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="존재하지 않는 캐릭터입니다.")
    await moderation.block_character(db, member_id=member_id, character_id=character_id)


@router.delete("/characters/{character_id}/block", status_code=status.HTTP_204_NO_CONTENT)
async def unblock(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    await moderation.unblock_character(db, member_id=member_id, character_id=character_id)


@router.get("/members/me/blocks", response_model=BlockListResponse)
async def list_blocks(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = (
        await db.execute(
            select(CharacterBlock.character_id, Character.name)
            .join(Character, Character.id == CharacterBlock.character_id)
            .where(CharacterBlock.member_id == member_id)
            .order_by(CharacterBlock.id.desc())
        )
    ).all()
    return BlockListResponse(
        blocks=[BlockedCharacter(character_id=cid, name=name) for cid, name in rows]
    )
