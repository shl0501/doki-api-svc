"""회원 탈퇴 — App Store 심사 요건(5.1.1)이라 앱 안에서 끝나야 한다.

서비스용 연관은 삭제한다. 결제 원장은 법정 보존을 위해 회원 FK만 끊어 분리하고,
외래키가 없는 사용자 이벤트 로그는 명시적으로 삭제한다.
"""

from __future__ import annotations

import logging

from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.credit.payment import Payment
from app.models.member.member import Member
from app.models.observability.event_log import EventLog

logger = logging.getLogger(__name__)


async def delete_me(db: AsyncSession, member_id: int) -> bool:
    """회원과 연관 데이터를 삭제한다. 없는 회원이면 False."""
    member = await db.get(Member, member_id)
    if member is None:
        return False

    # 결제 원장은 회원 데이터와 분리해 법정기간 동안 보관한다. provider_payment_id와
    # order_no로 분쟁 대응은 가능하지만 탈퇴 회원을 서비스 프로필과 다시 연결하지 않는다.
    await db.execute(
        update(Payment).where(Payment.member_id == member_id).values(member_id=None)
    )
    # EventLog에는 FK가 없어 ORM cascade 대상이 아니다. 탈퇴 뒤 회원 식별자가 남지 않게 한다.
    await db.execute(delete(EventLog).where(EventLog.member_id == member_id))
    await db.delete(member)
    await db.commit()
    logger.info("member.deleted member_id=%s", member_id)
    return True
