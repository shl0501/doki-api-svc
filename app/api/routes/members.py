from datetime import date

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.content_access import access_denied
from app.api.schemas.member import (
    AdultSelfDeclarationRequest,
    AdultSelfDeclarationResponse,
    MeResponse,
    ContentPreferencesUpdateRequest,
    PreferencesResponse,
    PreferencesUpdateRequest,
    ProfileUpdateRequest,
)
from app.db.session import get_db
from app.services.member import delete_me, get_me
from app.services.content_access import (
    ADULT_REQUIRED,
    REGION_RESTRICTED,
    ContentAccessDenied,
    adult_gate,
)
from app.services.member.adult_self_declaration import declare_adult
from app.services.member.age import is_old_enough_to_sign_up
from app.services.member.preferences import account_locale_for_member, update_content_locale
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
    locale = account_locale_for_member(result.member)
    return MeResponse(
        content_locale=locale.content_locale,
        id=result.member.id,
        email=result.member.email,
        nickname=result.member.nickname,
        credit_balance=result.credit_balance,
        following_count=result.following_count,
        birth_date=result.member.birth_date.isoformat() if result.member.birth_date else None,
        gender=result.member.gender,
        preferred_locale=locale.preferred_locale,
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
    if not is_old_enough_to_sign_up(body.birth_date, date.today()):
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
    locale = account_locale_for_member(member)
    return MeResponse(
        content_locale=locale.content_locale,
        id=member.id,
        email=member.email,
        nickname=member.nickname,
        credit_balance=result.credit_balance if result else 0,
        following_count=result.following_count if result else 0,
        birth_date=member.birth_date.isoformat() if member.birth_date else None,
        gender=member.gender,
        preferred_locale=locale.preferred_locale,
    )


@router.patch("/members/me/preferences", response_model=PreferencesResponse | ContentPreferencesUpdateRequest)
async def update_my_preferences(
    body: PreferencesUpdateRequest | ContentPreferencesUpdateRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """회원의 화면·새 콘텐츠·새 통화에 쓸 계정 언어를 저장한다."""
    if isinstance(body, ContentPreferencesUpdateRequest):
        member = await update_content_locale(db, member_id, content_locale=body.content_locale)
        if member is None:
            raise HTTPException(status_code=404, detail="회원을 찾을 수 없습니다.")
        return ContentPreferencesUpdateRequest(content_locale=account_locale_for_member(member).content_locale)
    member = await update_preferred_locale(
        db,
        member_id,
        preferred_locale=body.preferred_locale,
    )
    if member is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="회원을 찾을 수 없습니다.")
    return PreferencesResponse(preferred_locale=account_locale_for_member(member).preferred_locale)


@router.post(
    "/members/me/adult-self-declaration", response_model=AdultSelfDeclarationResponse
)
async def adult_self_declaration(
    body: AdultSelfDeclarationRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """해외 접속자의 "18세 이상입니다" 자기 신고(웹 성인 잠금의 `self_declare`).

    국내(KR) 접속이면 409 `IDENTITY_VERIFICATION_REQUIRED` — 본인인증으로 안내한다.
    차단 지역이면 403 `REGION_RESTRICTED`, 본인인증상 미성년이면 403 `ADULT_REQUIRED`.
    `is_adult: false` 는 기록하지 않고 지금 상태만 돌려준다.
    """
    if not body.is_adult:
        return AdultSelfDeclarationResponse(adult_gate=await adult_gate(db, member_id))
    try:
        member = await declare_adult(db, member_id)
    except ContentAccessDenied as exc:
        error = access_denied(exc)
        if exc.code not in (REGION_RESTRICTED, ADULT_REQUIRED):
            error.status_code = status.HTTP_409_CONFLICT
        raise error from exc
    if member is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="회원을 찾을 수 없습니다.")
    response = AdultSelfDeclarationResponse(
        adult_gate=await adult_gate(db, member_id),
        self_declared_at=member.adult_self_declared_at,
        country=member.adult_self_declared_country,
    )
    await db.commit()
    return response


@router.delete("/members/me", status_code=status.HTTP_204_NO_CONTENT)
async def delete_my_account(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """회원 탈퇴. 연관 데이터(대화 이력·크레딧·좋아요 등)가 함께 삭제된다."""
    deleted = await delete_me(db, member_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="회원을 찾을 수 없습니다.")
