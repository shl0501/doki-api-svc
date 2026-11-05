"""해외 접속자의 "18세 이상입니다" 자기 신고.

한국 휴대폰 본인인증(KCP)을 받을 수 없는 해외 사용자를 위한 길이다(사용자 결정
2026-10-07). 국내(KR) 접속에서는 받지 않는다 — 국내는 본인인증만 성인 근거다.
신고는 회원 행에 시각·국가·주로 남는다. 거짓 신고의 책임은 약관이 정한다.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member import Member
from app.services.content_access import (
    ADULT_REQUIRED,
    IDENTITY_VERIFICATION_REQUIRED,
    REGION_RESTRICTED,
    ContentAccessDenied,
    overseas_self_declare_enabled,
    region_blocks_adult,
)
from app.services.identity import get_identity, is_adult
from app.services.member.age import is_at_least_age
from app.services.viewer_region import current_viewer_region


async def declare_adult(db: AsyncSession, member_id: int) -> Member | None:
    """지금 접속 지역에서 자기 신고를 받아 기록한다. 받을 수 없으면 `ContentAccessDenied`
    — 국내라 본인인증으로 가야 하면 409 `IDENTITY_VERIFICATION_REQUIRED`, 차단 지역·미성년은 403.

    이미 신고했으면 처음 기록을 그대로 둔다(멱등). 회원이 없으면 None.
    """
    region = current_viewer_region()
    if region.is_domestic or not await overseas_self_declare_enabled(db):
        raise ContentAccessDenied(
            IDENTITY_VERIFICATION_REQUIRED,
            "이 지역에서는 휴대폰 본인인증으로 성인 여부를 확인합니다.",
            status_code=409,
        )
    if await region_blocks_adult(db, region):
        raise ContentAccessDenied(
            REGION_RESTRICTED,
            "이 지역에서는 성인 콘텐츠를 볼 수 없습니다.",
        )
    identity = await get_identity(db, member_id)
    if identity is not None and identity.verified_at is not None and not is_adult(identity):
        raise ContentAccessDenied(
            ADULT_REQUIRED,
            "미성년 회원은 성인 콘텐츠를 이용할 수 없습니다.",
        )

    member = await db.get(Member, member_id)
    if member is None:
        return None
    if member.birth_date is None or not is_at_least_age(member.birth_date, 18, date.today()):
        raise ContentAccessDenied(
            ADULT_REQUIRED,
            "18세 미만 회원은 성인 콘텐츠를 이용할 수 없습니다.",
        )
    if member.adult_self_declared_at is None:
        member.adult_self_declared_at = datetime.now(timezone.utc)
        member.adult_self_declared_country = region.country
        member.adult_self_declared_region = region.subdivision
        await db.flush()
    return member
