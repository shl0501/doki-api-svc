from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.content_locale import resolve_content_locale
from app.models.member.content_locale import ContentLocale
from app.api.schemas.moderation import (
    BlockedCharacter,
    BlockListResponse,
    ReportRequest,
    ReportResponse,
)
from app.db.session import get_db
from app.models.character.character import Character
from app.services import moderation
from app.services.character.errors import CharacterNotFound

router = APIRouter(prefix="/api/v1", tags=["moderation"])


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
        raise CharacterNotFound("존재하지 않는 캐릭터입니다.")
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
    locale: ContentLocale | None = None,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = await moderation.blocked_characters(
        db, member_id, locale=await resolve_content_locale(db, locale, member_id)
    )
    return BlockListResponse(
        blocks=[BlockedCharacter(character_id=cid, name=name) for cid, name in rows]
    )
