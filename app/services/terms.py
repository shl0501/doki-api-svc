from __future__ import annotations

from collections.abc import Iterable
from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.ui_locale import (
    DEFAULT_JURISDICTION,
    DEFAULT_UI_LOCALE,
    FOREIGN_FALLBACK_UI_LOCALE,
    SUPPORTED_UI_LOCALES,
)
from app.config import get_settings
from app.models.terms.terms_document import TermsDocument


async def latest_documents(
    db: AsyncSession,
    *,
    locale: str = DEFAULT_UI_LOCALE,
    jurisdiction: str = "KR",
    effective_on: date | None = None,
) -> list[TermsDocument]:
    """요청 언어·법역에 맞는 문서 종류별 최신 버전을 반환한다.

    우선순위는 정확한 법역 → 같은 언어 GLOBAL → 영어 GLOBAL → 한국어 KR이다. 영어 단계는 지원하는
    한국어 밖 계정 언어에만 있다 — 문서가 아직 게시되지 않은 언어(예: zh-HK)에 한국어 대신 영어 약관을
    보여 주기 위해서다. 지원하지 않는 언어는 지금처럼 한국어 KR로 떨어진다.
    응답에는 실제 선택된 locale/jurisdiction을 돌려 클라이언트가 무엇을 보여 줬는지 기록할 수 있게 한다.
    """
    effective_on = effective_on or date.today()
    candidates = (
        (locale, jurisdiction),
        (locale, "GLOBAL"),
        *(
            ((FOREIGN_FALLBACK_UI_LOCALE, "GLOBAL"),)
            if locale in SUPPORTED_UI_LOCALES and locale != DEFAULT_UI_LOCALE
            else ()
        ),
        (DEFAULT_UI_LOCALE, DEFAULT_JURISDICTION),
    )
    for candidate_locale, candidate_jurisdiction in dict.fromkeys(candidates):
        documents = await _latest_documents_exact(
            db,
            locale=candidate_locale,
            jurisdiction=candidate_jurisdiction,
            effective_on=effective_on,
        )
        if documents:
            return documents
    return []


async def _latest_documents_exact(
    db: AsyncSession,
    *,
    locale: str,
    jurisdiction: str,
    effective_on: date,
) -> list[TermsDocument]:
    latest = (
        select(TermsDocument.doc_key, func.max(TermsDocument.version).label("version"))
        .where(
            TermsDocument.locale == locale,
            TermsDocument.jurisdiction == jurisdiction,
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
            & (TermsDocument.version == latest.c.version)
            & (TermsDocument.locale == locale)
            & (TermsDocument.jurisdiction == jurisdiction),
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
