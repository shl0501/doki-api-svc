from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.member import (
    MeResponse,
    ContentPreferencesUpdateRequest,
    PreferencesResponse,
    PreferencesUpdateRequest,
    ProfileUpdateRequest,
)
from app.db.session import get_db
from app.services.member import delete_me, get_me
from app.services.member.preferences import update_content_locale
from app.services.member.profile import update_preferred_locale, update_profile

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
        content_locale=result.member.content_locale,
        id=result.member.id,
        email=result.member.email,
        nickname=result.member.nickname,
        credit_balance=result.credit_balance,
        following_count=result.following_count,
        birth_date=result.member.birth_date.isoformat() if result.member.birth_date else None,
        gender=result.member.gender,
        preferred_locale=result.member.preferred_locale,
    )


@router.patch("/members/me", response_model=MeResponse)
async def update_my_profile(
    body: ProfileUpdateRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """가입 직후 프로필 저장 — 닉네임·생년월일·성별.

    만 18세 미만은 약관과 AI 공급자 이용 조건상 가입할 수 없다. 동의 화면 체크에 더해 생년월일로도 거른다.
    """
    today = date.today()
    try:
        cutoff = today.replace(year=today.year - 18)
    except ValueError:  # 2월 29일생 보정
        cutoff = today.replace(year=today.year - 18, day=28)
    if body.birth_date > cutoff:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="만 18세 이상만 이용할 수 있습니다.",
        )
    if body.birth_date.year < 1900:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="생년월일을 확인해 주세요.",
        )

    member = await update_profile(
        db,
        member_id,
        nickname=body.nickname,
        birth_date=body.birth_date,
        gender=body.gender,
    )
    if member is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="회원을 찾을 수 없습니다.")

    result = await get_me(db, member_id)
    return MeResponse(
        content_locale=member.content_locale,
        id=member.id,
        email=member.email,
        nickname=member.nickname,
        credit_balance=result.credit_balance if result else 0,
        following_count=result.following_count if result else 0,
        birth_date=member.birth_date.isoformat() if member.birth_date else None,
        gender=member.gender,
        preferred_locale=member.preferred_locale,
    )


@router.patch("/members/me/preferences", response_model=PreferencesResponse | ContentPreferencesUpdateRequest)
async def update_my_preferences(
    body: PreferencesUpdateRequest | ContentPreferencesUpdateRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """회원의 기기 공통 UI 언어를 저장한다."""
    if isinstance(body, ContentPreferencesUpdateRequest):
        member = await update_content_locale(db, member_id, content_locale=body.content_locale)
        if member is None:
            raise HTTPException(status_code=404, detail="회원을 찾을 수 없습니다.")
        return ContentPreferencesUpdateRequest(content_locale=member.content_locale)
    member = await update_preferred_locale(
        db,
        member_id,
        preferred_locale=body.preferred_locale,
    )
    if member is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="회원을 찾을 수 없습니다.")
    return PreferencesResponse(preferred_locale=body.preferred_locale)


@router.delete("/members/me", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_account(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """회원 탈퇴. 연관 데이터(대화 이력·크레딧·좋아요 등)가 함께 삭제된다."""
    deleted = await delete_me(db, member_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="회원을 찾을 수 없습니다.")
