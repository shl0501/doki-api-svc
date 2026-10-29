"""회원 탈퇴 — App Store 심사 요건(5.1.1)이라 앱 안에서 끝나야 한다.

지우고 남기는 범위는 DB FK 의 `ondelete` 하나가 정한다. 여기서는 회원 행 하나를 DELETE 하고,
ORM 은 자식 행을 따로 읽어 지우지 않는다(`Member` 관계의 `passive_deletes`).

- 서비스용 연관(로그인·기기·동의·대화·지갑 등)은 `CASCADE` 로 지운다.
- 거래 기록은 법정 보존(처리방침 「대금결제·공급 기록 5년」, 약관 제11조 「거래기록 분리 보관」)
  을 위해 `SET NULL` 로 회원 끈만 비우고 남긴다: 결제(`payment`), 크레딧 원장(`credit_history`)·
  lot(`credit_lot`)·lot 이동(`credit_lot_movement`), 상품 구매(`member_product_purchase`),
  특별행동 권한(`member_special_clip_entitlement`), 사진 해금(`member_photo_unlock`).
- 외래키가 없는 사용자 이벤트 로그는 명시적으로 삭제한다.
"""

from __future__ import annotations

import logging

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member import Member
from app.models.observability.event_log import EventLog

logger = logging.getLogger(__name__)


async def delete_me(db: AsyncSession, member_id: int) -> bool:
    """회원을 지우고 거래 기록은 회원에서 끊어 남긴다. 없는 회원이면 False."""
    # EventLog에는 FK가 없어 ondelete 대상이 아니다. 탈퇴 뒤 회원 식별자가 남지 않게 한다.
    await db.execute(delete(EventLog).where(EventLog.member_id == member_id))
    deleted = await db.execute(delete(Member).where(Member.id == member_id))
    if deleted.rowcount == 0:
        await db.rollback()
        return False
    await db.commit()
    logger.info("member.deleted member_id=%s", member_id)
    return True
