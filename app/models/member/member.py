from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character_follow import CharacterFollow
    from app.models.character.character_swipe import CharacterSwipe
    from app.models.chatting.chatting_room import ChattingRoom
    from app.models.credit.billing_key import BillingKey
    from app.models.credit.credit_history import CreditHistory
    from app.models.gallery.gallery_like import GalleryLike
    from app.models.member.auth_session import AuthSession
    from app.models.member.member_auth import MemberAuth
    from app.models.member.member_character import MemberCharacter
    from app.models.member.member_consent import MemberConsent, MemberConsentHistory
    from app.models.member.member_device import MemberDevice
    from app.models.member.member_identity import MemberIdentity
    from app.models.member.member_photo_unlock import MemberPhotoUnlock
    from app.models.member.member_social_auth import MemberSocialAuth
    from app.models.credit.payment import Payment
    from app.models.credit.user_credit import UserCredit
    from app.models.shorts.shorts_like import ShortsLike
    from app.models.chatting.video_chatting import VideoChatting


class Member(Base):
    __tablename__ = "member"
    __table_args__ = (
        CheckConstraint(
            "preferred_locale IS NULL OR preferred_locale IN ('ko-KR', 'en-US', 'ja-JP', 'hi-IN', 'es-ES')",
            name="ck_member_preferred_locale",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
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

    # 탈퇴가 지우고 남기는 범위는 DB FK 의 `ondelete` 하나가 정한다(`services.member.delete`).
    # 그래서 관계마다 `passive_deletes` 를 둬 ORM 이 자식 행을 따로 읽어 지우지 않게 한다.
    # 거래 기록(원장·사진 해금·결제)은 `SET NULL` 로 남으므로 delete cascade 도 걸지 않는다.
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
    photo_unlocks: Mapped[list["MemberPhotoUnlock"]] = relationship(
        back_populates="member",
        passive_deletes=True,
    )
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="member",
        passive_deletes=True,
    )
    # 결제 원장과 달리 빌키는 탈퇴와 함께 지운다. 남길 법적 이유가 없고,
    # 남기면 "탈퇴한 회원의 결제수단"이 서버에 계속 있는 셈이 된다.
    billing_keys: Mapped[list["BillingKey"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    user_credits: Mapped[list["UserCredit"]] = relationship(
        back_populates="member",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    credit_histories: Mapped[list["CreditHistory"]] = relationship(
        back_populates="member",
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
