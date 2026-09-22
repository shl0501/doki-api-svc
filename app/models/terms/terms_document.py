from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class TermsDocument(Base):
    """약관 문서. 개정할 때마다 같은 doc_key 로 version 을 올려 새 행을 넣는다.

    기존 행을 고치지 않는 이유 — 어떤 회원이 어느 버전에 동의했는지가 법적
    증빙이라, 게시했던 본문은 그대로 남아 있어야 한다.
    """

    __tablename__ = "terms_document"
    __table_args__ = (
        UniqueConstraint(
            "doc_key",
            "version",
            "locale",
            "jurisdiction",
            name="uq_terms_doc_version_locale_region",
        ),
        CheckConstraint("version > 0", name="ck_terms_document_version_positive"),
        CheckConstraint(
            "consent_version > 0", name="ck_terms_document_consent_version_positive"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: terms_of_service / privacy_policy / privacy_consent / marketing.
    doc_key: Mapped[str] = mapped_column(String(50), index=True)
    version: Mapped[int] = mapped_column(SmallInteger, default=1)
    #: 본문 언어. UI 언어와 독립적으로 요청하며 BCP 47 형태를 쓴다.
    locale: Mapped[str] = mapped_column(
        String(20), default="ko-KR", server_default="ko-KR", index=True
    )
    #: 적용 법역. GLOBAL은 특정 지역 문서가 없을 때 쓰는 공통본이다.
    jurisdiction: Mapped[str] = mapped_column(
        String(16), default="KR", server_default="KR", index=True
    )
    #: 필수 문서 중 하나라도 바뀔 때 올리는 전체 동의 묶음 버전.
    consent_version: Mapped[int] = mapped_column(SmallInteger, default=1, server_default="1")
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    #: 필수 동의 문서인가. 필수 문서의 consent_version이 오르면 앱이 재동의를 받는다.
    is_required: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    effective_at: Mapped[date] = mapped_column(Date)
    #: 문서 종류를 분리·대체할 때 기존 게시본은 지우지 않고 노출만 끝낸다.
    #: 예: v1의 `privacy`를 `privacy_policy`와 `privacy_consent`로 분리.
    retired_at: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
