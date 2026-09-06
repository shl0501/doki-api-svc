from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON, Uuid

from app.db.base import Base


class MemberChapterSettlement(Base):
    """chat-svc 가 낸 정산을 우리가 반영한 기록(ADR-0017).

    **이 표의 존재 이유는 멱등성이다.** 호감도 누적(`relationship.settle_run`)은 절대값이
    아니라 **델타**를 더하므로, 같은 정산이 두 번 도착하면 호감도가 두 번 오른다. 지금까지
    중복이 막힌 유일한 이유는 `affinity_base` 가 지워진다는 부수효과였지 이벤트를 dedupe
    해서가 아니었다. `run_id` UNIQUE 가 그 자리를 대신한다.

    부수적으로 이 표가 **챕터별 PASS run id** 를 남긴다. playthrough 를 은퇴시키면
    chat-svc 는 "어느 run 에서 이어받나"를 스스로 계산할 수 없고 우리가
    `carryoverFromRunId` 로 실어 보내야 하는데, 그 값의 출처가 여기다.

    회원 축 데이터라 시드 대상이 아니다(`scripts/seed.py` 의 `EXCLUDED_TABLES`).
    """

    __tablename__ = "member_chapter_settlement"
    __table_args__ = (
        # 멱등키. chat-svc 의 run 하나는 한 번만 반영된다.
        UniqueConstraint("run_id", name="uq_member_chapter_settlement_run"),
        CheckConstraint(
            "outcome IN ('PASS','FAIL')",
            name="ck_member_chapter_settlement_outcome",
        ),
        # "이 회원이 이 캐릭터의 이 챕터를 언제 깼나" 조회.
        Index(
            "idx_member_chapter_settlement_pair",
            "member_id",
            "character_id",
            "chapter_uid",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("member.id", ondelete="CASCADE"), nullable=False, index=True
    )
    character_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("character.id", ondelete="CASCADE"), nullable=False
    )
    #: 어느 챕터의 정산인가. 원장의 `character_chapter.chapter_uid` 와 같은 축이다.
    chapter_uid: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    #: chat-svc run id. 이것이 멱등키다.
    run_id: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(String(8), nullable=False)
    #: 정산 시점 4축. 감사용이고 누적 계산에는 쓰지 않는다(누적은 델타로 이미 반영된다).
    axes: Mapped[Optional[dict]] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
