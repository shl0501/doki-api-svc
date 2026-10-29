from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.content_access import (
    ContentAccessDenied,
    require_character_access,
    require_character_ref_access,
)
from app.services.viewer import Viewer


def access_denied(exc: ContentAccessDenied) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": exc.code, "message": exc.message},
    )


async def require_character(
    db: AsyncSession,
    *,
    character_id: int,
    member_id: int | None,
    viewer: Viewer | None = None,
):
    try:
        character = await require_character_access(
            db, character_id=character_id, member_id=member_id, viewer=viewer
        )
    except ContentAccessDenied as exc:
        raise access_denied(exc) from exc
    if character is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="캐릭터를 찾을 수 없습니다.",
        )
    return character


async def require_character_ref(
    db: AsyncSession, *, character_ref: str, member_id: int | None
):
    try:
        character = await require_character_ref_access(
            db, character_ref=character_ref, member_id=member_id
        )
    except ContentAccessDenied as exc:
        raise access_denied(exc) from exc
    if character is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="캐릭터를 찾을 수 없습니다.",
        )
    return character
