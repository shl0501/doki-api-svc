from __future__ import annotations

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class AppConfig(Base):
    """앱에 내려주는 운영 설정 키-값. 고객센터 이메일, 사업자 정보처럼
    앱 업데이트 없이 바꿔야 하는 값들이 산다."""

    __tablename__ = "app_config"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
