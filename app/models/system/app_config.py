from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, String, Text, false, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AppConfig(Base):
    """배포 없이 바꾸는 운영 설정 키-값.

    키마다 타입과 허용 범위는 `app.services.app_settings` 가 선언한다. 여기에는 값과,
    그 값을 앱에 내려줘도 되는지만 둔다.
    """

    __tablename__ = "app_config"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    #: `GET /api/v1/app/config` 는 이 값이 참인 행만 내려준다. 기본은 비공개다 —
    #: 행을 넣는 사람이 공개를 잊는 쪽이 비공개를 잊는 쪽보다 안전하다.
    is_public: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false()
    )
    description: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
