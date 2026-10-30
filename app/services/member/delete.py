"""회원 탈퇴 — App Store 심사 요건(5.1.1)이라 앱 안에서 끝나야 한다.

회원(서비스 신원)과 거래 당사자(`models.member.party`)는 번호가 같지만 생명 주기가 다르다.
탈퇴는 회원 행 하나를 DELETE 하고, 지우는 범위는 DB FK 의 `ondelete` 하나가 정한다(ORM 은 자식
행을 따로 읽어 지우지 않는다 — `Member` 관계의 `passive_deletes`).

- 서비스용 연관(로그인·기기·동의·대화·통화·팔로우·빌링키 등)은 회원을 가리키므로 `CASCADE` 로
  지워진다. 목록은 `services.member.retention.DELETED_WITH_MEMBER` 이고 계약 시험이 FK 와 대조한다.
- 거래 기록(결제·지갑·원장·lot·구매·쇼츠 권한·특별행동 권한·사진 해금·신고)은 당사자를
  가리키므로 그대로 남는다. 처리방침 「대금결제·공급 기록 5년」「신고 기록 처리 완료 후 3년」,
  약관 제11조 「거래기록 분리 보관」에 따른 것이고, 기한이 지나면 `retention.purge_expired` 가
  기록마다 파기한다. 탈퇴 뒤에 오는 결제 확정·취소·스토어 환불도 그 결제 행에서 처리된다.
- 남은 크레딧은 소멸로 원장에 적어 지갑을 0 으로 만든다.
- 분쟁 대응에 쓸 이메일·소셜 계정만 당사자 연락처로 옮겨 적는다. 본인인증 정보(CI)는 남기지 않는다.
- 외래키가 없는 사용자 이벤트 로그는 명시적으로 삭제한다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member import Member
from app.models.member.member_social_auth import MemberSocialAuth
from app.models.member.party import PartyContact
from app.models.observability.event_log import EventLog
from app.services.credit import forfeit_credits

logger = logging.getLogger(__name__)


async def delete_me(db: AsyncSession, member_id: int) -> bool:
    """회원을 지우고 거래 당사자와 그 기록은 남긴다. 없는 회원이면 False."""
    # 회원 행을 먼저 잠근다. 늦게 온 결제 확정은 이 행을 공유 잠금으로 읽으므로 둘의 순서가
    # 정해진다(`payment.complete.confirm_paid`).
    member = await db.scalar(select(Member).where(Member.id == member_id).with_for_update())
    if member is None:
        await db.rollback()
        return False

    await forfeit_credits(db, member_id=member_id)
    socials = (
        await db.execute(
            select(MemberSocialAuth.social_type, MemberSocialAuth.social_account)
            .where(MemberSocialAuth.member_id == member_id)
            .order_by(MemberSocialAuth.id)
        )
    ).all()
    db.add(
        PartyContact(
            party_id=member_id,
            email=member.email,
            social_accounts=[{"type": kind, "account": account} for kind, account in socials],
            withdrawn_at=datetime.now(timezone.utc),
        )
    )
    await db.flush()
    # EventLog에는 FK가 없어 ondelete 대상이 아니다. 탈퇴 뒤 회원 식별자가 남지 않게 한다.
    await db.execute(delete(EventLog).where(EventLog.member_id == member_id))
    await db.execute(delete(Member).where(Member.id == member_id))
    await db.commit()
    logger.info("member.deleted member_id=%s", member_id)
    return True
