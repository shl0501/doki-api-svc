from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member import Member
from app.models.member.member_consent import MemberConsent, MemberConsentHistory


async def get_consent(db: AsyncSession, member_id: int) -> MemberConsent | None:
    return await db.scalar(select(MemberConsent).where(MemberConsent.member_id == member_id))


async def _lock_member(db: AsyncSession, member_id: int) -> Member | None:
    """회원별 동의 갱신을 직렬화해 최초 생성 시 unique-key 경합을 막는다."""
    return await db.scalar(select(Member).where(Member.id == member_id).with_for_update())


async def accept_terms(
    db: AsyncSession,
    *,
    member_id: int,
    terms_version: int,
    marketing_opt_in: bool,
    source: str,
    locale: str,
    jurisdiction: str,
) -> MemberConsent | None:
    """필수 약관과 선택 마케팅 동의를 함께 저장하고 제출 이력을 남긴다."""
    if await _lock_member(db, member_id) is None:
        return None

    now = datetime.now(timezone.utc)
    row = await get_consent(db, member_id)
    if row is None:
        row = MemberConsent(member_id=member_id, last_source=source)
        db.add(row)

    row.terms_version = terms_version
    row.terms_locale = locale
    row.terms_jurisdiction = jurisdiction
    row.required_terms_agreed_at = now
    row.marketing_opt_in = marketing_opt_in
    row.marketing_updated_at = now
    row.last_source = source
    row.updated_at = now
    db.add(
        MemberConsentHistory(
            member_id=member_id,
            event_type="terms_accepted",
            terms_version=terms_version,
            terms_locale=locale,
            terms_jurisdiction=jurisdiction,
            marketing_opt_in=marketing_opt_in,
            source=source,
            occurred_at=now,
        )
    )
    await db.commit()
    await db.refresh(row)
    return row


async def update_marketing(
    db: AsyncSession,
    *,
    member_id: int,
    marketing_opt_in: bool,
    source: str,
) -> MemberConsent | None:
    """마케팅 동의 상태를 바꾸고 실제 상태 전환일 때만 감사 이력을 추가한다."""
    if await _lock_member(db, member_id) is None:
        return None

    now = datetime.now(timezone.utc)
    row = await get_consent(db, member_id)
    if row is None:
        row = MemberConsent(
            member_id=member_id,
            marketing_opt_in=marketing_opt_in,
            marketing_updated_at=now,
            last_source=source,
            updated_at=now,
        )
        db.add(row)
        changed = True
    else:
        changed = row.marketing_opt_in != marketing_opt_in
        if changed:
            row.marketing_opt_in = marketing_opt_in
            row.marketing_updated_at = now
            row.last_source = source
            row.updated_at = now

    if changed:
        db.add(
            MemberConsentHistory(
                member_id=member_id,
                event_type="marketing_opted_in" if marketing_opt_in else "marketing_opted_out",
                terms_version=row.terms_version,
                terms_locale=row.terms_locale,
                terms_jurisdiction=row.terms_jurisdiction,
                marketing_opt_in=marketing_opt_in,
                source=source,
                occurred_at=now,
            )
        )
        await db.commit()
        await db.refresh(row)
    return row
