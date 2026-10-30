"""회원이 없는 거래 당사자의 기록은 기록마다 보존 기한이 지나면 파기한다(PostgreSQL).

기한은 처리방침 `app/legal/documents_v2.py` 를 따른다: 대금결제·공급 기록 5년, 신고 기록은
처리 완료 후 3년. 처리되지 않은 신고는 기한이 시작되지 않았으므로 지우지 않는다.
회원이 살아 있는 당사자의 기록은 기한과 상관없이 건드리지 않는다.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.db.base import Base
from app.services.member.retention import purge_expired
from tests.integration.test_call_finalization_postgres import pg_factory as _pg_factory

pg_factory = _pg_factory
pytestmark = pytest.mark.asyncio

NOW = datetime(2032, 1, 1, tzinfo=timezone.utc)
OLD = NOW - timedelta(days=365 * 5 + 30)
RECENT = NOW - timedelta(days=365)


async def _ins(db, table: str, **values) -> None:
    await db.execute(Base.metadata.tables[table].insert().values(**values))


async def _trades(db, party_id: int, base: int, at: datetime) -> None:
    """당사자 하나의 거래 한 묶음: 충전·소비 원장, 구매, 권한, 사진 해금, 결제."""
    await _ins(db, "credit_lot", id=base, user_credit_id=party_id, credit_type="paid",
               initial_amount=10, remaining_amount=0)
    await _ins(db, "credit_history", id=base, party_id=party_id, user_credit_id=party_id,
               change_amount=10, created_at=at)
    await _ins(db, "credit_lot_movement", credit_history_id=base, credit_lot_id=base,
               amount_delta=10)
    for n in (1, 2, 3):
        await _ins(db, "credit_history", id=base + n, party_id=party_id,
                   user_credit_id=party_id, change_amount=-10, created_at=at)
    await _ins(db, "member_product_purchase", id=base, party_id=party_id, product_id=1,
               credit_history_id=base + 1, idempotency_key=f"buy-{base}", product_code="p1",
               product_name="p", credit_price=10, price_version=1, spent_paid_credit=10,
               spent_free_credit=0, purchased_at=at)
    await _ins(db, "member_shorts_entitlement", party_id=party_id, shorts_id=base,
               purchase_id=base, granted_at=at)
    await _ins(db, "member_special_clip_entitlement", party_id=party_id,
               character_action_id=base, credit_history_id=base + 2,
               idempotency_key=f"clip-{base}", credit_price=10, spent_paid_credit=10,
               spent_free_credit=0, granted_at=at)
    await _ins(db, "member_photo_unlock", party_id=party_id, character_photo_id=base,
               spent_credit=10, credit_history_id=base + 3, unlocked_at=at)
    await _ins(db, "payment", party_id=party_id, credit_package_id=1, order_no=f"dk_{base}",
               status="PAID", created_at=at, updated_at=at)


async def _seed(db) -> None:
    await _ins(db, "character", id=1)
    await _ins(db, "media", id=1, media_type="image")
    await _ins(db, "product", id=1, code="p1", name="p", credit_price=10)
    for base in (100, 200, 300):
        await _ins(db, "shorts", id=base, character_id=1, media_id=1)
        await _ins(db, "character_action", id=base, character_id=1, media_id=1, label="a")
    for photo in (100, 200, 300):
        await _ins(db, "character_photo", id=photo, character_id=1, media_id=1,
                   photo_key=f"k{photo}", scenario="s")
    await _ins(db, "credit_package", id=1, paid_credit=10, price=100)

    # 1: 탈퇴한 당사자 — 오래된 거래 묶음과 최근 거래 묶음, 신고 셋.
    await _ins(db, "party", id=1)
    await _ins(db, "party_contact", party_id=1, email="gone@example.com", withdrawn_at=RECENT)
    await _ins(db, "user_credit", id=1, party_id=1, paid_credit=0, free_credit=0, total_credit=0)
    await _trades(db, 1, 100, OLD)
    await _trades(db, 1, 200, RECENT)
    await _ins(db, "content_report", party_id=1, target_type="character", target_id=1,
               reason="other", status="resolved", resolved_at=NOW - timedelta(days=365 * 3 + 30))
    await _ins(db, "content_report", party_id=1, target_type="character", target_id=2,
               reason="other", status="resolved", resolved_at=RECENT)
    await _ins(db, "content_report", party_id=1, target_type="character", target_id=3,
               reason="other", status="pending", created_at=OLD)

    # 3: 회원이 살아 있는 당사자 — 오래된 거래도 그대로 둔다.
    await _ins(db, "party", id=3)
    await _ins(db, "member", id=3, status="active")
    await _ins(db, "user_credit", id=3, party_id=3, paid_credit=0, free_credit=0, total_credit=0)
    await _trades(db, 3, 300, OLD)


async def _count(db, table: str, where: str = "") -> int:
    return await db.scalar(text(f"SELECT count(*) FROM {table} {where}"))


async def test_only_expired_records_of_parties_without_a_member_are_purged(pg_factory):
    async with pg_factory() as db:
        await _seed(db)
        await db.commit()

    async with pg_factory() as db:
        await purge_expired(db, now=NOW)

    async with pg_factory() as db:
        # 탈퇴한 당사자의 오래된 묶음은 사라지고 최근 묶음은 남는다.
        for table, column in (
            ("credit_history", "id"), ("member_product_purchase", "id"),
            ("credit_lot", "id"),
        ):
            assert await _count(db, table, f"WHERE {column} BETWEEN 100 AND 199") == 0, table
            assert await _count(db, table, f"WHERE {column} BETWEEN 200 AND 299") > 0, table
        assert await _count(db, "payment", "WHERE order_no = 'dk_100'") == 0
        assert await _count(db, "payment", "WHERE order_no = 'dk_200'") == 1
        assert await _count(db, "member_photo_unlock", "WHERE character_photo_id = 100") == 0
        assert await _count(db, "member_photo_unlock", "WHERE character_photo_id = 200") == 1
        assert await _count(db, "member_special_clip_entitlement", "WHERE party_id = 1") == 1
        assert await _count(db, "member_shorts_entitlement", "WHERE party_id = 1") == 1

        # 신고: 처리 완료 3년 지난 것만 지운다. 처리되지 않은 신고는 오래돼도 남는다.
        assert sorted((await db.execute(text(
            "SELECT target_id FROM content_report WHERE party_id = 1"
        ))).scalars()) == [2, 3]

        # 회원이 살아 있는 당사자는 그대로다.
        assert await _count(db, "credit_history", "WHERE party_id = 3") == 4
        assert await _count(db, "payment", "WHERE party_id = 3") == 1

        assert await _count(db, "party", "WHERE id = 1") == 1


async def test_party_is_purged_once_nothing_is_left_to_keep(pg_factory):
    async with pg_factory() as db:
        await _ins(db, "character", id=1)
        await _ins(db, "media", id=1, media_type="image")
        await _ins(db, "credit_package", id=1, paid_credit=10, price=100)
        await _ins(db, "party", id=1)
        await _ins(db, "party_contact", party_id=1, email="gone@example.com", withdrawn_at=OLD)
        await _ins(db, "user_credit", id=1, party_id=1, paid_credit=0, free_credit=0,
                   total_credit=0)
        await _ins(db, "payment", party_id=1, credit_package_id=1, order_no="dk_1",
                   status="PAID", created_at=OLD, updated_at=OLD)
        # 거래가 하나도 없는 탈퇴 당사자.
        await _ins(db, "party", id=2)
        await _ins(db, "party_contact", party_id=2, withdrawn_at=RECENT)
        await db.commit()

    async with pg_factory() as db:
        await purge_expired(db, now=NOW)

    async with pg_factory() as db:
        assert await _count(db, "party") == 0
        assert await _count(db, "party_contact") == 0
        assert await _count(db, "user_credit") == 0
        assert await _count(db, "payment") == 0
