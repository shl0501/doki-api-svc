from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, ForeignKey, Integer, String, func, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CharacterCategory(Base):
    """홈 '캐릭터 소개' 밑 칩(남자·여자·애니·기타 …).

    칩을 앱에 박지 않고 행으로 둔다. 칩을 더하거나 이름·순서를 바꾸는 일은 행을 고치는
    것으로 끝나고 앱 배포가 필요 없다. '전체'는 행이 아니다 — 앱이 늘 맨 앞에 붙인다.
    """

    __tablename__ = "character_category"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: 바뀌지 않는 이름. 앱 요청(`?category=`)과 통계가 이 값으로 가리킨다. 화면 글자는 `labels`.
    key: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    #: 언어별 화면 글자(`{"ko": "애니", "en": "Anime"}`). 없는 언어는 ko, 그것도 없으면 key.
    labels: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False, default=dict
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    #: 끄면 칩 목록에서 빠지고 `?category=` 로도 고를 수 없다. 연결 행은 남는다.
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    def label(self, locale: str) -> str:
        labels = self.labels or {}
        return labels.get(locale) or labels.get("ko") or self.key


class CharacterCategoryMember(Base):
    """캐릭터가 어느 칩에 나오는지. 한 캐릭터가 여러 칩에 들 수 있다(애니 남캐 → 남자·애니).

    '기타'도 자동 계산이 아니라 운영자가 넣는 연결이다. "다른 칩에 없는 캐릭터"로 계산하면
    새 칩을 만들 때마다 기타에 있던 캐릭터가 저절로 빠진다.
    """

    __tablename__ = "character_category_member"

    category_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("character_category.id", ondelete="CASCADE"), primary_key=True
    )
    character_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("character.id", ondelete="CASCADE"), primary_key=True, index=True
    )
