from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base
from app.models.media.access_tier import ContentAccessTier

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.media.media import Media
    from app.models.shorts.shorts_like import ShortsLike


class Shorts(Base):
    __tablename__ = "shorts"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    media_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("media.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: 노출 순서. **큰 값이 먼저** 나온다. 같으면 최신(id 내림차순)이다.
    #:
    #: 기본값 0 은 "순서를 정하지 않았다"는 뜻이고, 그때 목록은 예전처럼 최신순이다.
    #: 그래서 이 컬럼이 생겨도 손대지 않은 쇼츠의 순서는 바뀌지 않는다.
    #:
    #: 올리고 싶은 편에만 양수를 준다(예: 1000). 내리려면 음수를 준다.
    #: 값을 촘촘히 쓰지 않는 이유는 사이에 하나를 끼울 때 전부 다시 매기지 않기
    #: 위해서다 — 100·200·300 처럼 띄워 두면 150 으로 사이에 넣을 수 있다.
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0", default=0
    )
    #: 유료 표시. paid 면 앱이 피드·그리드에 자물쇠를 얹는다.
    #:
    #: 기본값이 free 라 기존 쇼츠는 전부 무료로 남는다 — 컬럼이 생겼다고 이미 올라간
    #: 편이 잠기면 안 된다.
    #:
    #: 여기까지는 **표시**만이다. 실제로 잠그고 크레딧을 받는 흐름(해금 기록)은 아직
    #: 없다 — 사진의 `member_photo_unlock` 에 해당하는 표가 쇼츠·갤러리에는 없으므로,
    #: 이 값만 보고 원본 URL 을 숨기면 푼 사람도 다시 잠긴다. 그래서 응답의 URL 은
    #: 지금도 그대로 나가고, 가림은 클라이언트가 한다.
    access_tier: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=ContentAccessTier.DEFAULT,
        server_default=ContentAccessTier.DEFAULT,
    )
    #: 해금에 드는 크레딧. free 면 NULL 이다. 값이 있으면 앱이 자물쇠 옆에 이 숫자를
    #: 띄운다. 나중에 해금이 붙어도 차감 금액은 그때 기록에 따로 남긴다(사진과 같다).
    unlock_cost: Mapped[Optional[int]] = mapped_column(Integer)
    caption: Mapped[Optional[str]] = mapped_column(Text)
    sound: Mapped[Optional[str]] = mapped_column(String(255))
    like_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    comment_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    character: Mapped["Character"] = relationship(back_populates="shorts")
    media: Mapped["Media"] = relationship(back_populates="shorts_links")
    likes_records: Mapped[list["ShortsLike"]] = relationship(
        back_populates="shorts",
        cascade="all, delete-orphan",
    )
