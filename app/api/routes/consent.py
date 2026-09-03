from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.consent import (
    ConsentAcceptRequest,
    ConsentResponse,
    MarketingConsentUpdateRequest,
    MemberConsentResponse,
)
from app.db.session import get_db
from app.models.member.member_consent import MemberConsent
from app.services import terms
from app.services.member import consent

router = APIRouter(prefix="/api/v1/members/me/consent", tags=["consent"])


def _response(row: MemberConsent | None, *, current_version: int) -> ConsentResponse:
    return ConsentResponse(
        current_version=current_version,
        consent=None
        if row is None
        else MemberConsentResponse(
            terms_version=row.terms_version,
            required_terms_agreed_at=row.required_terms_agreed_at,
            marketing_opt_in=row.marketing_opt_in,
            marketing_updated_at=row.marketing_updated_at,
        ),
    )


@router.get("", response_model=ConsentResponse)
async def read_consent(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> ConsentResponse:
    current_version = await terms.current_consent_version(db)
    return _response(await consent.get_consent(db, member_id), current_version=current_version)


@router.put("", response_model=ConsentResponse)
async def accept_consent(
    body: ConsentAcceptRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> ConsentResponse:
    current_version = await terms.current_consent_version(db)
    if body.terms_version != current_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="약관 버전이 변경되었습니다. 최신 약관을 확인해 주세요.",
        )
    row = await consent.accept_terms(
        db,
        member_id=member_id,
        terms_version=current_version,
        marketing_opt_in=body.marketing_opt_in,
        source=body.source,
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="회원을 찾을 수 없습니다.")
    return _response(row, current_version=current_version)


@router.patch("/marketing", response_model=ConsentResponse)
async def update_marketing_consent(
    body: MarketingConsentUpdateRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> ConsentResponse:
    current_version = await terms.current_consent_version(db)
    row = await consent.update_marketing(
        db,
        member_id=member_id,
        marketing_opt_in=body.marketing_opt_in,
        source=body.source,
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="회원을 찾을 수 없습니다.")
    return _response(row, current_version=current_version)
