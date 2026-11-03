from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, JSON, String, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CharacterProfileCard(Base):
    """프로필 카드의 언어별 한 줄 — 새 신상 항목과 단계별로 열리는 TMI.

    `character` 의 신상 컬럼은 한국어 한 벌뿐이다. 프로필 카드에 새로 싣는 항목과 다른
    언어의 번역을 여기에 둔다. `ko` 줄은 새 항목(MBTI·음식·음료…)만 채우고, 이름·소개
    같은 기존 항목의 정본은 계속 `character` 다. `en`·`ja`·`hi` 줄은 기존 항목의 번역도 싣고,
    비어 있는 칸은 한국어 값으로 떨어진다.
    """

    __tablename__ = "character_profile_card"
    __table_args__ = (
        UniqueConstraint("character_id", "locale", name="uq_character_profile_card"),
        CheckConstraint("locale IN ('ko','en','ja','hi','es','yue')", name="ck_character_profile_card_locale"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("character.id", ondelete="CASCADE"), nullable=False
    )
    locale: Mapped[str] = mapped_column(String(5), nullable=False, server_default=text("'ko'"), default="ko")

    # 기존 신상 항목의 번역. 한국어 줄에서는 비워 둔다.
    name: Mapped[str | None] = mapped_column(String(255))
    tagline: Mapped[str | None] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    job: Mapped[str | None] = mapped_column(String(100))
    hobby: Mapped[str | None] = mapped_column(String(255))
    likes: Mapped[str | None] = mapped_column(String(255))
    tmi: Mapped[str | None] = mapped_column(Text)

    # 프로필 카드에 새로 싣는 항목.
    mbti: Mapped[str | None] = mapped_column(String(4))
    favorite_foods: Mapped[str | None] = mapped_column(String(255))
    favorite_drink: Mapped[str | None] = mapped_column(String(100))
    dislikes: Mapped[str | None] = mapped_column(String(255))
    ideal_date: Mapped[str | None] = mapped_column(String(255))
    everyday_habit: Mapped[str | None] = mapped_column(String(255))
    #: `[{"text": "...", "reveal_stage": 1}]`. `reveal_stage` 는 그 TMI 가 열리는 관계
    #: 단계(0=처음부터)다. 아직 못 간 단계의 TMI 는 문장을 빼고 잠긴 칸으로 내려간다.
    tmi_items: Mapped[list[dict] | None] = mapped_column(
        JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
    )
    #: 카드·탐색에 `#칩` 으로 그리는 성격·분위기·관심사 낱말. `["다정함", "야구덕후"]`.
    #: 최대 4개, 각 1~12자, `#` 없이 적는다. PostgreSQL 에서는 CHECK
    #: `ck_character_profile_card_tags`(133) 가 막고, 묶음 로더가 먼저 같은 규칙을 본다.
    tags: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
    )

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )
