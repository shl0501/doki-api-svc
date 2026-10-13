from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.account_locale import (
    AccountLocale, PreferredLocale, account_locale, content_locale_for,
    preferred_locale_for,
)
from app.models.member.content_locale import ContentLocale
from app.models.member.member import Member


def account_locale_for_member(member: Member) -> AccountLocale:
    """Compatibility fields are derived from the single persisted selection."""
    return account_locale(member.preferred_locale)


async def read_account_locale(db: AsyncSession, member_id: int) -> AccountLocale | None:
    # Keep row presence separate from a NULL (unset) preferred locale.
    row = (await db.execute(select(Member.preferred_locale).where(
        Member.id == member_id,
    ))).one_or_none()
    return None if row is None else account_locale(row.preferred_locale)


async def update_account_locale(
    db: AsyncSession, member_id: int, *, preferred_locale: PreferredLocale,
) -> Member | None:
    """Persist the complete account selection in one column and one commit."""
    if preferred_locale is None:
        raise ValueError("An account language selection is required")
    content_locale_for(preferred_locale)
    member = (await db.execute(
        update(Member).where(Member.id == member_id).values(
            preferred_locale=preferred_locale,
        ).returning(Member).execution_options(populate_existing=True, synchronize_session=False)
    )).scalar_one_or_none()
    if member is None:
        return None
    await db.commit()
    return member


async def update_content_locale(
    db: AsyncSession, member_id: int, *, content_locale: ContentLocale,
) -> Member | None:
    """Legacy content-only request selects the same account language."""
    return await update_account_locale(
        db, member_id, preferred_locale=preferred_locale_for(content_locale),
    )
