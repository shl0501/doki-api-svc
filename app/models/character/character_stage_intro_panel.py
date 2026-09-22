from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, SmallInteger, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character_stage import CharacterStage


class IntroPanelType:
    """웹툰 인트로 패널 종류.

    앱은 모르는 값을 조용히 건너뛰는 계약이라, 종류를 늘려도(예: DIALOGUE·VIDEO)
    CHECK 완화 마이그레이션 한 번이면 되고 앱 재심사가 필요 없다.
    """

    MONOLOGUE = "MONOLOGUE"  # 주인공 속마음 말풍선
    PHOTO = "PHOTO"  # 장면 사진. text 는 캡션(선택)
    TRANSITION = "TRANSITION"  # "그녀가 돌아본다" 같은 전환 라인 — 이 뒤에 통화가 열린다

    ALL = frozenset({MONOLOGUE, PHOTO, TRANSITION})


class CharacterStageIntroPanel(Base):
    """통화 직전 웹툰 인트로의 패널 한 칸(독백·사진·전환).

    `character_stage_intro_page`(제목+본문 넘김 4장)를 대체하는 새 형식. 패널을
    순서대로 스크롤해 읽고, 끝나면 통화 버튼이 열린다. 내용·순서·개수·형식이 전부
    행으로 표현되므로 콘텐츠 교체는 DB 만으로 끝난다 — 앱은 렌더러다.

    통화 첫 대사는 여기 없다 — chat-svc `opening:stream` 소관이다
    (`CallStageOption.intro` 주석 참고).
    """

    __tablename__ = "character_stage_intro_panel"
    __table_args__ = (
        UniqueConstraint("character_stage_id", "panel_no", name="uq_stage_intro_panel"),
        CheckConstraint("panel_no >= 1", name="ck_stage_intro_panel_no"),
        CheckConstraint(
            "panel_type IN ('MONOLOGUE','PHOTO','TRANSITION')",
            name="ck_stage_intro_panel_type",
        ),
        # 사진 패널만 이미지를 갖는다. 컷이 제작되기 전에는 행을 넣지 않는다 —
        # 빈 사진 자리를 서빙해서 앱이 placeholder 를 그리게 하지 않기 위해서다.
        CheckConstraint(
            "(panel_type = 'PHOTO') = (image_url IS NOT NULL)",
            name="ck_stage_intro_panel_image_scope",
        ),
        # 글 패널(독백·전환)은 문구가 필수. 사진 캡션(text)만 선택이다.
        CheckConstraint(
            "panel_type = 'PHOTO' OR text IS NOT NULL",
            name="ck_stage_intro_panel_text_required",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_stage_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("character_stage.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    panel_no: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    panel_type: Mapped[str] = mapped_column(String(20), nullable=False)
    #: MONOLOGUE·TRANSITION 은 본문, PHOTO 는 캡션. 줄바꿈은 `\n` 그대로 저장한다.
    text: Mapped[str | None] = mapped_column(Text)
    image_url: Mapped[str | None] = mapped_column(Text)

    character_stage: Mapped["CharacterStage"] = relationship(back_populates="intro_panels")
