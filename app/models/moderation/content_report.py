from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ReportTargetType(StrEnum):
    MESSAGE = "message"
    SHORTS = "shorts"
    GALLERY = "gallery"
    CHARACTER = "character"


class ReportReason(StrEnum):
    SEXUAL = "sexual"          # 음란·선정성
    VIOLENCE = "violence"      # 폭력·혐오
    ILLEGAL = "illegal"        # 불법 정보
    PRIVACY = "privacy"        # 개인정보·권리 침해
    OTHER = "other"


class ReportStatus(StrEnum):
    PENDING = "pending"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class ContentReport(Base):
    """부적절 콘텐츠 신고. App Store 1.2 대응 — 접수만 하는 게 아니라
    admin 에서 pending 을 보고 조치한 흔적이 남아야 한다.

    target_id 에 FK 를 걸지 않는다 — 대상 유형이 여러 테이블에 걸치고,
    신고된 콘텐츠가 삭제된 뒤에도 신고 기록은 증빙으로 남아야 한다.
    """

    __tablename__ = "content_report"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: 신고한 거래 당사자. 신고 기록은 처리 완료 후 3년 보관이라(처리방침) 신고자가 탈퇴해도 남는다.
    party_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("party.id", ondelete="CASCADE"), nullable=False, index=True
    )
    target_type: Mapped[str] = mapped_column(String(20), nullable=False)
    target_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    #: 대화 메시지 신고일 때 원문을 함께 남긴다. 이력이 삭제돼도 신고는 검토 가능해야 한다.
    snapshot: Mapped[Optional[str]] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(String(20), nullable=False)
    detail: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default=ReportStatus.PENDING)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    #: 처리를 끝낸 시각. 보존 기한(3년)이 여기서 시작한다. 처리 전이면 비어 있고 파기하지 않는다.
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
