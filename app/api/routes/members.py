from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.member import MeResponse
from app.db.session import get_db
from app.services.member import get_me

router = APIRouter(prefix="/api/v1", tags=["members"])


@router.get("/members/me", response_model=MeResponse)
async def read_me(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    result = await get_me(db, member_id)
    if result is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="회원을 찾을 수 없습니다.")
    return MeResponse(
        id=result.member.id,
        email=result.member.email,
        nickname=result.member.nickname,
        credit_balance=result.credit_balance,
        following_count=result.following_count,
    )
