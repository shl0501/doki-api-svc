from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas.terms import TermsDocumentResponse, TermsResponse
from app.config import get_settings
from app.db.session import get_db
from app.models.member.ui_locale import DEFAULT_UI_LOCALE
from app.services import terms

router = APIRouter(prefix="/api/v1", tags=["terms"])


@router.get("/terms", response_model=TermsResponse)
async def read_terms(
    locale: Annotated[str, Query(pattern=r"^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$")] = DEFAULT_UI_LOCALE,
    jurisdiction: Annotated[str, Query(pattern=r"^[A-Z]{2,8}$")] = "KR",
    db: AsyncSession = Depends(get_db),
) -> TermsResponse:
    """문서 종류별 현재 약관. 가입 전에도 보여야 하므로 인증은 요구하지 않는다."""
    documents = await terms.latest_documents(
        db, locale=locale, jurisdiction=jurisdiction
    )
    actual_locale = documents[0].locale if documents else locale
    actual_jurisdiction = documents[0].jurisdiction if documents else jurisdiction
    return TermsResponse(
        consent_version=terms.consent_version(documents),
        locale=actual_locale,
        jurisdiction=actual_jurisdiction,
        documents=[
            TermsDocumentResponse(
                id=document.id,
                doc_key=document.doc_key,
                version=document.version,
                locale=document.locale,
                jurisdiction=document.jurisdiction,
                title=document.title,
                body=get_settings().redact_business_address(document.body),
                is_required=document.is_required,
                effective_at=document.effective_at,
            )
            for document in documents
        ],
    )
