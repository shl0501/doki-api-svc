from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey, Integer, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.media.media import Media


class ProfileUsage:
    """character_media.usage_type 표준 값(프로필 슬롯 구분).

    프로필은 여러 개일 수 있고, 탐색(스와이프) 화면에서 재생되는 영상과 단순 사진의
    성격이 달라 usage_type 값으로 구분한다. media.media_type(image/video)과 함께 검증한다.
    """

    EXPLORE_VIDEO = "explore_video"  # 탐색(스와이프)용 프로필 영상 → media_type='video'
    PROFILE_PHOTO = "profile_photo"  # 기본 프로필 사진 → media_type='image'
    # 관계 단계별 미리보기 영상(ADR-0016의 stage 축) → media_type='video', stage 필수.
    # 단계가 오르면 의상·장소가 통째로 바뀌므로 "이번 단계의 그 사람"을 보여 주는 자리다.
    STAGE_PREVIEW = "stage_preview"

    ALL = frozenset({EXPLORE_VIDEO, PROFILE_PHOTO, STAGE_PREVIEW})
    # stage 값을 반드시 함께 받아야 하는 슬롯.
    STAGE_SCOPED = frozenset({STAGE_PREVIEW})
    # 영상이어야 하는 슬롯.
    VIDEO_ONLY = frozenset({EXPLORE_VIDEO, STAGE_PREVIEW})


class CharacterMedia(Base):
    __tablename__ = "character_media"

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
    usage_type: Mapped[str] = mapped_column(String(100), nullable=False)
    content_order: Mapped[Optional[int]] = mapped_column(Integer)
    # 관계 단계(1..3). stage_preview 에만 값이 있고, 단계와 무관한 슬롯은 NULL 이다.
    # 같은 media 에 배치를 여러 개 달 수 있으므로(자산 1 : 배치 N), 영상 한 편을
    # explore_video 로도 stage_preview 로도 쓸 때 파일은 하나로 유지된다.
    stage: Mapped[Optional[int]] = mapped_column(SmallInteger)

    character: Mapped["Character"] = relationship(back_populates="media_links")
    media: Mapped["Media"] = relationship(back_populates="character_media_links")
