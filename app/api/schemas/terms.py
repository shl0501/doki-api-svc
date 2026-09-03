from datetime import date

from pydantic import BaseModel


class TermsDocumentResponse(BaseModel):
    doc_key: str
    version: int
    title: str
    body: str
    is_required: bool
    effective_at: date


class TermsResponse(BaseModel):
    consent_version: int
    documents: list[TermsDocumentResponse]
