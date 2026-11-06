from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, BigInteger, Boolean, DateTime, Integer, String, Text, func, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class HomeBanner(Base):
    """홈 맨 위 넘겨 보는 배너(새 캐릭터·새 기능·이벤트).

    글자·그림·누르면 갈 곳·기간을 전부 행으로 둔다. 배너를 바꾸는 일은 앱 배포 없이
    운영 API(`/api/v1/admin/content/banners`)로 끝난다.
    """

    __tablename__ = "home_banner"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: 언어별 글자. `{"ko": {"badge": "새 캐릭터", "title": "…", "subtitle": "…"}}`.
    #: 요청 언어에 title 이 없으면 ko 를 쓰고, ko 에도 없으면 그 배너를 내리지 않는다.
    texts: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB, "postgresql"), nullable=False, default=dict
    )
    #: 완성된 주소(CDN 등). 비우면 앱은 글자만 그린다.
    image_url: Mapped[str | None] = mapped_column(Text)
    #: 누르면 갈 곳. character(값=캐릭터 id)·shorts·explore·subscription(구독 화면)·url(값=주소)·none.
    #: 앱이 모르는 종류면 눌러도 아무 일도 하지 않는다 — 새 종류를 먼저 넣어도 옛 앱이 깨지지 않는다.
    link_type: Mapped[str] = mapped_column(String(30), nullable=False, default="none", server_default="none")
    link_value: Mapped[str | None] = mapped_column(Text)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    #: 보여 줄 나라(ISO alpha-2 대문자 목록, CloudFront 접속 국가). 비우면(null) 모든 나라.
    #: 나라마다 다른 배너를 걸 때 쓴다 — 같은 자리에 나라별 행을 여럿 둔다.
    countries: Mapped[list | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    #: 빼는 나라. 나라별 행을 둔 나라를 "그 밖의 나라" 행에서 뺄 때 쓴다. 비우면 빼지 않는다.
    excluded_countries: Mapped[list | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    #: 노출 기간. 비우면 그쪽 끝이 열려 있다.
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    def shown_in(self, country: str) -> bool:
        """이 나라 접속에 보이는가. countries 가 비어 있으면 어디서나, excluded_countries 에 든 나라는 빼고."""
        code = country.upper()
        if self.excluded_countries and code in {c.upper() for c in self.excluded_countries}:
            return False
        return not self.countries or code in {c.upper() for c in self.countries}

    def text_for(self, locale: str) -> dict[str, str] | None:
        """요청 언어 → ko 순으로 title 이 있는 묶음. 없으면 None(내리지 않는다)."""
        texts = self.texts or {}
        for code in (locale, "ko"):
            chosen = texts.get(code) or {}
            if chosen.get("title"):
                return chosen
        return None
