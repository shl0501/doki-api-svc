"""Provision inactive monthly plans after content seeding. Read-only unless --execute."""
import argparse
import asyncio

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import AsyncSessionLocal
from app.models.credit.credit_package import CreditPackage
from app.models.credit.subscription import SubscriptionPlan

CATALOG = (
    ("ping_daily", "PING Daily", 10, 180, 300),
    ("ping_plus", "PING Plus", 25, 300, 600),
    ("ping_premium", "PING Premium", 60, 600, 1500),
)


async def seed_catalog(db: AsyncSession, *, execute: bool = False) -> list[str]:
    if execute:
        # Serializes only catalog provisioning; no member or wallet rows are locked.
        await db.execute(text("SELECT pg_advisory_xact_lock(782134062)"))
    actions = []
    missing = []
    for product, title, messages, seconds, credits in CATALOG:
        plan = await db.get(SubscriptionPlan, product)
        if plan is not None:
            package = await db.get(CreditPackage, plan.credit_package_id)
            if (plan.base_plan_id, plan.daily_messages, plan.daily_seconds) != ("monthly", messages, seconds) or package is None or (package.paid_credit, package.bonus_credit, package.price, package.offer_code) != (credits, 0, 0, product):
                raise RuntimeError(f"{product}: existing configuration differs; no changes committed")
            actions.append(f"KEEP {product}")
        else:
            if await db.scalar(select(CreditPackage.id).where(CreditPackage.offer_code == product).limit(1)) is not None:
                raise RuntimeError(f"{product}: orphan package exists; inspect before provisioning")
            actions.append(f"ADD {product}: sales_enabled=false")
            missing.append((product, title, messages, seconds, credits))
    if execute:
        for product, title, messages, seconds, credits in missing:
            package = CreditPackage(paid_credit=credits, bonus_credit=0, price=0, offer_code=product)
            db.add(package)
            await db.flush()
            db.add(SubscriptionPlan(product_id=product, title=title, base_plan_id="monthly", daily_messages=messages,
                                    daily_seconds=seconds, credit_package_id=package.id, sales_enabled=False))
        await db.flush()
    return actions


async def main(execute: bool) -> None:
    async with AsyncSessionLocal() as db:
        async with db.begin():
            actions = await seed_catalog(db, execute=execute)
        print("COMMITTED" if execute else "READ-ONLY PLAN")
        print("\n".join(actions))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true")
    asyncio.run(main(parser.parse_args().execute))
