from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.consent import (
    ActionConsentRequest,
    ActionConsentResponse,
    ConsentAcceptRequest,
    ConsentResponse,
    MarketingConsentUpdateRequest,
    MemberConsentResponse,
)
from app.db.session import get_db
from app.models.member.action_consent import ActionConsent
from app.models.member.member import Member
from app.models.member.member_consent import MemberConsent
from app.models.member.ui_locale import DEFAULT_UI_LOCALE
from app.services import terms
from app.services.member import consent
from app.services.member.age import is_old_enough_to_sign_up

router = APIRouter(prefix="/api/v1/members/me/consent", tags=["consent"])

_ACTION_DOCUMENTS = {
    "payment": ("payment_terms", "payment_privacy_consent", "payment_third_party"),
    "subscription": ("payment_terms", "payment_privacy_consent", "payment_third_party"),
    "identity_verification": ("identity_privacy_consent",),
}


def _response(row: MemberConsent | None, *, current_version: int) -> ConsentResponse:
    return ConsentResponse(
        current_version=current_version,
        consent=None
        if row is None
        else MemberConsentResponse(
            terms_version=row.terms_version,
            terms_locale=row.terms_locale,
            terms_jurisdiction=row.terms_jurisdiction,
            required_terms_agreed_at=row.required_terms_agreed_at,
            marketing_opt_in=row.marketing_opt_in,
            marketing_updated_at=row.marketing_updated_at,
        ),
    )


@router.get("", response_model=ConsentResponse)
async def read_consent(
    locale: Annotated[str, Query(pattern=r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")] = DEFAULT_UI_LOCALE,
    jurisdiction: Annotated[str, Query(pattern=r"^[A-Z]{2,8}$")] = "KR",
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> ConsentResponse:
    documents = await terms.latest_documents(db, locale=locale, jurisdiction=jurisdiction)
    current_version = terms.consent_version(documents)
    return _response(await consent.get_consent(db, member_id), current_version=current_version)


@router.put("", response_model=ConsentResponse)
async def accept_consent(
    body: ConsentAcceptRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> ConsentResponse:
    documents = await terms.latest_documents(
        db, locale=body.locale, jurisdiction=body.jurisdiction
    )
    current_version = terms.consent_version(documents)
    actual_locale = documents[0].locale if documents else body.locale
    actual_jurisdiction = (
        documents[0].jurisdiction if documents else body.jurisdiction
    )
    if body.terms_version != current_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="약관 버전이 변경되었습니다. 최신 약관을 확인해 주세요.",
        )
    member = await db.get(Member, member_id)
    if member is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="회원을 찾을 수 없습니다.")
    if member.birth_date is not None and not is_old_enough_to_sign_up(
        member.birth_date, date.today()
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="만 16세 이상만 서비스를 이용할 수 있습니다.",
        )
    row = await consent.accept_terms(
        db,
        member_id=member_id,
        terms_version=current_version,
        marketing_opt_in=body.marketing_opt_in,
        source=body.source,
        locale=actual_locale,
        jurisdiction=actual_jurisdiction,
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


@router.post("/actions", response_model=ActionConsentResponse)
async def record_action_consent(
    body: ActionConsentRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
) -> ActionConsent:
    """거래·인증 시작 직전 동의를 현재 게시 문서 버전과 요청 식별자에 묶어 남긴다."""
    existing = await db.scalar(
        select(ActionConsent).where(
            ActionConsent.member_id == member_id,
            ActionConsent.action == body.action,
            ActionConsent.request_id == body.request_id,
        )
    )
    if existing is not None:
        return existing

    documents = await terms.latest_documents(
        db, locale=body.locale, jurisdiction=body.jurisdiction
    )
    latest = {document.doc_key: document for document in documents}
    required_keys = _ACTION_DOCUMENTS[body.action]
    missing = [key for key in required_keys if key not in latest]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="동의 문서를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.",
        )
    row = ActionConsent(
        member_id=member_id,
        action=body.action,
        request_id=body.request_id,
        document_versions={key: latest[key].version for key in required_keys},
        locale=documents[0].locale,
        jurisdiction=documents[0].jurisdiction,
        source=body.source,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row
