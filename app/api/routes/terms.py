from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas.terms import TermsDocumentResponse, TermsResponse
from app.db.session import get_db
from app.services import terms

router = APIRouter(prefix="/api/v1", tags=["terms"])


@router.get("/terms", response_model=TermsResponse)
async def read_terms(db: AsyncSession = Depends(get_db)) -> TermsResponse:
    """문서 종류별 현재 약관. 가입 전에도 보여야 하므로 인증은 요구하지 않는다."""
    documents = await terms.latest_documents(db)
    return TermsResponse(
        consent_version=terms.consent_version(documents),
        documents=[
            TermsDocumentResponse(
                doc_key=document.doc_key,
                version=document.version,
                title=document.title,
                body=document.body,
                is_required=document.is_required,
                effective_at=document.effective_at,
            )
            for document in documents
        ],
    )
