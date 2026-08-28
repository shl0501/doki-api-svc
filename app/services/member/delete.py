"""회원 탈퇴 — App Store 심사 요건(5.1.1)이라 앱 안에서 끝나야 한다.

Member 의 모든 연관이 cascade="all, delete-orphan" 이므로 ORM 삭제 하나로
소셜 인증·대화방(이력 포함)·크레딧·결제·좋아요·기기 토큰까지 함께 지워진다.
새 연관을 붙일 때 cascade 를 빼먹으면 여기서 FK 위반으로 터진다 — 그게 신호다.
"""

from __future__ import annotations

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member import Member

logger = logging.getLogger(__name__)


async def delete_me(db: AsyncSession, member_id: int) -> bool:
    """회원과 연관 데이터를 삭제한다. 없는 회원이면 False."""
    member = await db.get(Member, member_id)
    if member is None:
        return False

    await db.delete(member)
    await db.commit()
    logger.info("member.deleted member_id=%s", member_id)
    return True
