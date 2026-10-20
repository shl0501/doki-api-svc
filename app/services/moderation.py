"""차단·신고. 차단은 노출 필터의 원본이고, 신고는 admin 검토 큐에 쌓인다."""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.moderation.character_block import CharacterBlock
from app.models.moderation.content_report import ContentReport, ReportStatus
from app.services.character.profile_fields import localized_profile_fields


async def blocked_character_ids(db: AsyncSession, member_id: int | None) -> set[int]:
    """이 회원이 차단한 캐릭터 id. 목록 API 들이 노출 전에 이걸로 거른다."""
    if member_id is None:
        return set()
    rows = await db.scalars(
        select(CharacterBlock.character_id).where(CharacterBlock.member_id == member_id)
    )
    return set(rows.all())


async def blocked_characters(
    db: AsyncSession, member_id: int, *, locale: str = "ko"
) -> list[tuple[int, str | None]]:
    """이 회원이 차단한 (character_id, name) 목록. 차단 최신순."""
    rows = await db.execute(
        select(CharacterBlock.character_id, Character.name)
        .join(Character, Character.id == CharacterBlock.character_id)
        .where(CharacterBlock.member_id == member_id)
        .order_by(CharacterBlock.id.desc())
    )
    blocks = rows.all()
    profile_fields = await localized_profile_fields(db, [cid for cid, _ in blocks], locale)
    return [(cid, profile_fields.get(cid, {}).get("name") or name) for cid, name in blocks]


async def block_character(db: AsyncSession, *, member_id: int, character_id: int) -> None:
    """멱등 — 이미 차단돼 있으면 그대로 성공으로 본다."""
    db.add(CharacterBlock(member_id=member_id, character_id=character_id))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()


async def unblock_character(db: AsyncSession, *, member_id: int, character_id: int) -> None:
    await db.execute(
        delete(CharacterBlock).where(
            CharacterBlock.member_id == member_id,
            CharacterBlock.character_id == character_id,
        )
    )
    await db.commit()


async def create_report(
    db: AsyncSession,
    *,
    member_id: int,
    target_type: str,
    target_id: int,
    reason: str,
    detail: str | None,
    snapshot: str | None,
) -> ContentReport:
    report = ContentReport(
        member_id=member_id,
        target_type=target_type,
        target_id=target_id,
        reason=reason,
        detail=(detail or "").strip() or None,
        snapshot=(snapshot or "").strip() or None,
        status=ReportStatus.PENDING,
    )
    db.add(report)
    await db.commit()
    await db.refresh(report)
    return report
