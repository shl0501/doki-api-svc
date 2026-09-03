from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.terms.terms_document import TermsDocument


async def latest_documents(
    db: AsyncSession, *, effective_on: date | None = None
) -> list[TermsDocument]:
    """문서 종류별로 현재 효력이 있는 최신 버전을 반환한다."""
    effective_on = effective_on or date.today()
    latest = (
        select(TermsDocument.doc_key, func.max(TermsDocument.version).label("version"))
        .where(
            TermsDocument.effective_at <= effective_on,
            or_(
                TermsDocument.retired_at.is_(None),
                TermsDocument.retired_at > effective_on,
            ),
        )
        .group_by(TermsDocument.doc_key)
        .subquery()
    )
    rows = await db.scalars(
        select(TermsDocument)
        .join(
            latest,
            (TermsDocument.doc_key == latest.c.doc_key)
            & (TermsDocument.version == latest.c.version),
        )
        .order_by(TermsDocument.id)
    )
    return list(rows.all())


async def current_consent_version(db: AsyncSession) -> int:
    """필수 문서 중 현재 효력이 있는 최신 버전. 문서가 없으면 안전한 기본값."""
    return consent_version(await latest_documents(db))


def consent_version(documents: Iterable[TermsDocument]) -> int:
    """현재 문서 묶음에서 회원 동의 판정에 쓰는 전체 버전을 계산한다."""
    return max(
        (document.consent_version for document in documents if document.is_required),
        default=get_settings().terms_consent_version,
    )
