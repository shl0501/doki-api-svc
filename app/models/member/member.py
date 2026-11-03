from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base
from app.models.member.party import Party

if TYPE_CHECKING:
    from app.models.character.character_follow import CharacterFollow
    from app.models.character.character_swipe import CharacterSwipe
    from app.models.chatting.chatting_room import ChattingRoom
    from app.models.credit.billing_key import BillingKey
    from app.models.gallery.gallery_like import GalleryLike
    from app.models.member.auth_session import AuthSession
    from app.models.member.member_auth import MemberAuth
    from app.models.member.member_character import MemberCharacter
    from app.models.member.member_consent import MemberConsent, MemberConsentHistory
    from app.models.member.member_device import MemberDevice
    from app.models.member.member_identity import MemberIdentity
    from app.models.member.member_social_auth import MemberSocialAuth
    from app.models.shorts.shorts_like import ShortsLike
    from app.models.chatting.video_chatting import VideoChatting


class Member(Base):
    __tablename__ = "member"
    __table_args__ = (
        CheckConstraint(
            "preferred_locale IS NULL OR preferred_locale IN ('ko-KR', 'en-US', 'ja-JP', 'hi-IN', 'es-ES', 'zh-HK')",
            name="ck_member_preferred_locale",
        ),
    )

    #: 회원 번호는 거래 당사자 번호다(`models.member.party`). 탈퇴하면 이 행만 지우고 당사자는 남는다.
    id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("party.id", ondelete="CASCADE"), primary_key=True
    )
    nickname: Mapped[Optional[str]] = mapped_column(String(255))
    status: Mapped[Optional[str]] = mapped_column(String(50))
    email: Mapped[Optional[str]] = mapped_column(String(255))
    #: 가입 직후 프로필 입력 화면에서 받는다. 닉네임이 비어 있으면 앱이 그 화면을 띄운다.
    birth_date: Mapped[Optional[date]] = mapped_column(Date)
    gender: Mapped[Optional[str]] = mapped_column(String(10))
    #: 화면·새 대화·새 통화의 계정 언어. NULL은 미선택이며 앱의 기기 언어 초기 저장을 허용한다.
    preferred_locale: Mapped[Optional[str]] = mapped_column(String(10))
    created_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    #: 해외 접속에서 "18세 이상입니다"라고 스스로 신고한 시각. 본인인증이 아니다 —
    #: 해외(KR 아님) 접속에서만 성인 판정 근거가 된다(`services.content_access`).
    adult_self_declared_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    #: 신고 당시 접속 국가(ISO 3166-1 alpha-2)와 하위 지역. 기록용이다.
    adult_self_declared_country: Mapped[Optional[str]] = mapped_column(String(2))
    adult_self_declared_region: Mapped[Optional[str]] = mapped_column(String(3))

    party: Mapped[Party] = relationship()

    # 탈퇴가 지우는 범위는 DB FK 의 `ondelete` 하나가 정한다(`services.member.delete`).
    # 그래서 관계마다 `passive_deletes` 를 둬 ORM 이 자식 행을 따로 읽어 지우지 않게 한다.
    # 거래 기록은 회원이 아니라 거래 당사자를 가리키므로 여기에 없다.
    auth: Mapped[Optional["MemberAuth"]] = relationship(
        back_populates="member",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    social_auths: Mapped[list["MemberSocialAuth"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    character_follows: Mapped[list["CharacterFollow"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    gallery_likes: Mapped[list["GalleryLike"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    devices: Mapped[list["MemberDevice"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    # 결제 기록과 달리 빌키는 탈퇴와 함께 지운다. 남길 법적 이유가 없고,
    # 남기면 "탈퇴한 회원의 결제수단"이 서버에 계속 있는 셈이 된다.
    billing_keys: Mapped[list["BillingKey"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    member_characters: Mapped[list["MemberCharacter"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    chatting_rooms: Mapped[list["ChattingRoom"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    video_chattings: Mapped[list["VideoChatting"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    shorts_likes: Mapped[list["ShortsLike"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    auth_sessions: Mapped[list["AuthSession"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    character_swipes: Mapped[list["CharacterSwipe"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    identity: Mapped[Optional["MemberIdentity"]] = relationship(
        back_populates="member",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    consent: Mapped[Optional["MemberConsent"]] = relationship(
        back_populates="member",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    consent_history: Mapped[list["MemberConsentHistory"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __init__(self, **kwargs) -> None:
        # 회원은 언제나 자기 당사자 번호를 받는다. 번호를 정해 만들면 당사자도 같은 번호다.
        kwargs.setdefault("party", Party(id=kwargs.get("id")))
        super().__init__(**kwargs)
