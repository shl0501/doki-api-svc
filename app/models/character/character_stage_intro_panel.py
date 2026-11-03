from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, JSON, SmallInteger, String, Text, UniqueConstraint
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character_stage import CharacterStage


class IntroPanelType:
    """웹툰 인트로 패널 종류.

    앱은 모르는 값을 건너뛴다. 새 타입 콘텐츠를 적용하기 전에 해당 타입을
    지원하는 클라이언트를 먼저 배포한다.
    """

    MONOLOGUE = "MONOLOGUE"  # 주인공 속마음 말풍선
    PHOTO = "PHOTO"  # 장면 사진. text 는 캡션(선택). profile 이 있으면 그녀의 프로필 사진
    TRANSITION = "TRANSITION"  # "그녀가 돌아본다" 같은 전환 라인 — 이 뒤에 통화가 열린다

    MESSAGE = "MESSAGE"  # 연락처 교환 뒤 상대 메시지
    CHOICE = "CHOICE"  # 내 답장 또는 속마음의 선택과 반응
    ARRIVAL = "ARRIVAL"  # 실제 만남 직전 장소·행동

    ALL = frozenset({MONOLOGUE, PHOTO, TRANSITION, MESSAGE, CHOICE, ARRIVAL})


class CharacterStageIntroPanel(Base):
    """만남 전 이야기의 패널 한 칸(독백·사진·연락·선택·도착).

    `character_stage_intro_page`(제목+본문 넘김 4장)를 대체하는 새 형식. 패널을
    순서대로 스크롤해 읽고, 끝나면 통화 버튼이 열린다. 내용·순서·개수·형식이 전부
    행으로 표현되므로 콘텐츠 교체는 DB 만으로 끝난다 — 앱은 렌더러다.

    통화 첫 대사는 여기 없다 — chat-svc `opening:stream` 소관이다
    (`CallStageOption.intro` 주석 참고).
    """

    __tablename__ = "character_stage_intro_panel"
    __table_args__ = (
        UniqueConstraint("character_stage_id", "locale", "panel_no", name="uq_stage_intro_panel"),
        CheckConstraint("locale IN ('ko','en','ja','hi','es','yue')", name="ck_stage_intro_panel_locale"),
        CheckConstraint("panel_no >= 1", name="ck_stage_intro_panel_no"),
        CheckConstraint(
            "panel_type IN ('MONOLOGUE','PHOTO','TRANSITION','MESSAGE','CHOICE','ARRIVAL')",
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
        CheckConstraint("(panel_type = 'CHOICE') = (choices IS NOT NULL)", name="ck_stage_intro_panel_choices_scope"),
        CheckConstraint("(panel_type = 'ARRIVAL') = (action_text IS NOT NULL)", name="ck_stage_intro_panel_action_scope"),
        # 프로필(이름·상태 메시지)은 사진 패널에만 붙는다. 사진 패널이라도 없어도 된다.
        CheckConstraint("profile IS NULL OR panel_type = 'PHOTO'", name="ck_stage_intro_panel_profile_scope"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_stage_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("character_stage.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    #: 콘텐츠 언어(`ko`·`en`·`ja`·`hi`). 패널 한 벌이 언어마다 따로 있다. 요청한 언어의 벌이
    #: 없는 단계는 한국어 벌로 떨어진다.
    locale: Mapped[str] = mapped_column(String(5), nullable=False, server_default=sa_text("'ko'"), default="ko")
    panel_no: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    panel_type: Mapped[str] = mapped_column(String(20), nullable=False)
    #: MONOLOGUE·TRANSITION 은 본문, PHOTO 는 캡션. 줄바꿈은 `\n` 그대로 저장한다.
    text: Mapped[str | None] = mapped_column(Text)
    #: 사진의 원천 이름. 묶음 파일·시드가 "어느 그림인가"를 적는 자리다(옛 CDN 의 절대 URL 모양).
    #: 응답에 내려가는 주소가 아니다 — 주소는 `image_media_id` 의 파일 키로 만든다(ADR-0032).
    image_url: Mapped[str | None] = mapped_column(Text)
    #: 사진의 미디어. 배포 잡이 `image_url` 의 이름으로 찾아(없으면 올려) 채운다.
    image_media_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("media.id", ondelete="SET NULL"))

    choices: Mapped[list[dict] | None] = mapped_column(
        JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
    )
    presentation: Mapped[dict | None] = mapped_column(
        JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
    )
    #: PHOTO 가 그녀의 메신저 프로필 사진일 때 `{"name": str, "status": str | None}`.
    #: 채팅방 모드의 앱이 프로필 원형을 눌러 여는 사진으로 그린다. 없으면 평범한 장면 사진.
    profile: Mapped[dict | None] = mapped_column(
        JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
    )
    label: Mapped[str | None] = mapped_column(String(200))
    action_text: Mapped[str | None] = mapped_column(String(100))

    character_stage: Mapped["CharacterStage"] = relationship(back_populates="intro_panels")
