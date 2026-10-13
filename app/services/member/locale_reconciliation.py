"""Conditional Stage A repairs; transaction ownership belongs to the caller.

The private legacy projection deliberately does not depend on Member's ORM
columns. These helpers remain importable after Stage B and can be tested against
explicit legacy schemas; the operational CLI separately gates code and fleet.
"""

from dataclasses import dataclass

from sqlalchemy import BigInteger, Column, MetaData, String, Table, case, func, inspect, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.account_locale import (
    AccountLocale, PreferredLocale, content_locale_for, preferred_locale_from_legacy,
)
from app.models.member.content_locale import ContentLocale
from app.models.member.ui_locale import SUPPORTED_UI_LOCALES


_legacy_member = Table(
    "member", MetaData(),
    Column("id", BigInteger),
    Column("preferred_locale", String(10)),
    Column("content_locale", String(16)),
)


@dataclass(frozen=True, slots=True)
class LocaleRepair:
    member_id: int
    before_preferred_locale: PreferredLocale | None
    before_content_locale: ContentLocale
    after: AccountLocale


def plan_locale_repair(
    member_id: int, *, preferred_locale: PreferredLocale | None,
    content_locale: ContentLocale,
) -> LocaleRepair | None:
    preferred = preferred_locale_from_legacy(
        preferred_locale=preferred_locale, content_locale=content_locale,
    )
    after = AccountLocale(preferred, content_locale_for(preferred))
    if (preferred_locale, content_locale) == (after.preferred_locale, after.content_locale):
        return None
    return LocaleRepair(member_id, preferred_locale, content_locale, after)


async def apply_locale_repair(db: AsyncSession, repair: LocaleRepair) -> bool:
    """Compare ID and both original values, and never commit a caller's batch."""
    statement = update(_legacy_member).where(
        _legacy_member.c.id == repair.member_id,
        _legacy_member.c.preferred_locale.is_not_distinct_from(repair.before_preferred_locale),
        _legacy_member.c.content_locale.is_not_distinct_from(repair.before_content_locale),
    ).values(
        preferred_locale=repair.after.preferred_locale,
        content_locale=repair.after.content_locale,
    ).returning(_legacy_member.c.id)
    return (await db.execute(statement)).scalar_one_or_none() is not None


def _candidate_condition():
    preferred, content = _legacy_member.c.preferred_locale, _legacy_member.c.content_locale
    derived = case(
        {locale: content_locale_for(locale) for locale in SUPPORTED_UI_LOCALES},
        value=preferred, else_="__unsupported__",
    )
    return or_(
        preferred.is_(None) & (content != "ko"),
        preferred.is_not(None) & (content != derived),
    )


async def count_locale_repairs(db: AsyncSession) -> int:
    return int(await db.scalar(select(func.count()).select_from(_legacy_member).where(_candidate_condition())))


async def list_locale_repairs(
    db: AsyncSession, *, batch_size: int = 500, after_member_id: int | None = None,
) -> list[LocaleRepair]:
    """Bounded keyset scan of candidates, preserving their two original values."""
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    statement = select(_legacy_member).where(_candidate_condition())
    if after_member_id is not None:
        statement = statement.where(_legacy_member.c.id > after_member_id)
    rows = (await db.execute(statement.order_by(_legacy_member.c.id).limit(batch_size))).all()
    repairs = []
    for row in rows:
        repair = plan_locale_repair(row.id, preferred_locale=row.preferred_locale, content_locale=row.content_locale)
        if repair is not None:
            repairs.append(repair)
    return repairs


async def legacy_locale_columns_present(db: AsyncSession) -> bool:
    def present(session):
        inspector = inspect(session.connection())
        if not inspector.has_table("member"):
            return False
        columns = {column["name"] for column in inspector.get_columns("member")}
        return {"id", "preferred_locale", "content_locale"} <= columns
    return await db.run_sync(present)
