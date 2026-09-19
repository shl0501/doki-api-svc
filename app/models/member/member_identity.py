from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.member.member import Member


class MemberIdentity(Base):
    """휴대폰 본인인증(KCP) 결과. 회원당 한 행이다.

    ## member.birth_date 와 무엇이 다른가

    `member.birth_date`·`member.gender` 는 **사용자가 프로필에 직접 적은 값**이라
    성인 여부의 근거가 되지 못한다. 이 표의 값은 통신사가 확인해 준 값이고,
    그래서 둘을 한 곳에 담지 않는다 — 섞이면 어느 쪽이 근거인지 알 수 없게 된다.

    ## 무엇을 저장하고 무엇을 저장하지 않는가

    저장한다.

        ci            같은 사람이 계정을 여러 개 만드는 것을 막는 유일한 열쇠다.
                      본인인증을 하는 거의 유일한 실용적 이유이기도 하다.
        birth_date    성인 여부 판정의 근거. 판정 결과가 아니라 근거를 남긴다 —
                      성인 기준이 바뀌어도 다시 계산할 수 있다.
        gender·is_foreigner
                      약관·정산에서 요구될 수 있어 남긴다.

    저장하지 않는다.

        이름·전화번호  우리 서비스가 다시 쓸 곳이 없다. 본인확인기관과 포트원이 갖고 있고,
                      필요하면 `identity_verification_id` 로 다시 조회할 수 있다.
        di            상점별 식별자라 ci 가 있으면 우리에게 추가 정보가 없다.

    ## ci 는 왜 유일 제약을 걸지 않는가

    같은 사람이 계정을 여러 개 갖는 것을 **막을지 말지는 제품 정책**이고 아직
    정해지지 않았다. 지금 유일 제약을 걸면 재가입한 사람이 인증 단계에서 막히고,
    그 실패는 사용자에게 이유를 설명하기 어렵다. 대신 조회용 인덱스만 둬서
    정책이 정해지면 그때 중복을 세어 보고 제약을 걸 수 있게 한다.
    """

    __tablename__ = "member_identity"
    __table_args__ = (
        # 회원당 한 행. 재인증하면 이 행을 덮어쓴다.
        Index("uq_member_identity_member_id", "member_id", unique=True),
        # 같은 인증 건이 두 번 들어오는 것을 막는다(네트워크가 끊겨 앱이 재시도).
        Index(
            "uq_member_identity_verification_id", "identity_verification_id", unique=True
        ),
        Index("ix_member_identity_ci", "ci"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
    )
    #: 포트원 `identityVerificationId`. 감사·재조회의 열쇠다.
    identity_verification_id: Mapped[str] = mapped_column(String(255), nullable=False)
    #: 통신사(SKT·KT·LGU+ 및 알뜰폰). 포트원 `verifiedCustomer.operator`.
    operator: Mapped[Optional[str]] = mapped_column(String(20))
    ci: Mapped[Optional[str]] = mapped_column(String(255))
    birth_date: Mapped[Optional[date]] = mapped_column(Date)
    gender: Mapped[Optional[str]] = mapped_column(String(10))
    is_foreigner: Mapped[Optional[bool]] = mapped_column(Boolean)
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    member: Mapped["Member"] = relationship(back_populates="identity")
