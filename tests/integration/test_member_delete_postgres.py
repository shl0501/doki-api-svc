"""탈퇴는 크레딧으로 산 기록이 있어도 끝나고, 그 거래 기록은 회원에서 끊고 남긴다(PostgreSQL).

sqlite 스위트는 FK 를 켜지 않아 지우는 순서·`ondelete` 를 보지 못한다. 그래서 실제 DB 에서 본다.
보려는 것: 상품 구매·유료 특별행동·사진 해금이 있는 회원도 탈퇴되고, 원장·lot·lot 이동·구매·
특별행동 권한·사진 해금·결제는 회원 id 만 비운 채 남고, 나머지 회원 데이터는 지워진다.
"""

import pytest
from sqlalchemy import func, select, text

from app.db.base import Base
from app.services.member.delete import delete_me
from tests.integration.test_call_finalization_postgres import pg_factory as _pg_factory

pg_factory = _pg_factory
pytestmark = pytest.mark.asyncio

KEPT = (
    "credit_history",
    "credit_lot",
    "credit_lot_movement",
    "member_product_purchase",
    "member_special_clip_entitlement",
    "member_photo_unlock",
    "payment",
)
GONE = (
    "user_credit",
    "member_shorts_entitlement",
    "member_character",
    "chatting_room",
    "event_log",
)


async def _seed(db) -> None:
    async def ins(table: str, **values) -> None:
        await db.execute(Base.metadata.tables[table].insert().values(**values))

    await ins("member", id=1, status="active")
    await ins("character", id=1)
    await ins("media", id=1, media_type="image")
    await ins("user_credit", id=1, user_id=1, paid_credit=60, free_credit=0, total_credit=60)
    await ins("credit_lot", id=1, user_credit_id=1, credit_type="paid",
              initial_amount=100, remaining_amount=60)
    # 충전 한 줄과 소비 세 줄(상품·특별행동·사진). 소비마다 lot 이동이 붙는다.
    await ins("credit_history", id=1, member_id=1, user_credit_id=1)
    await ins("credit_lot_movement", credit_history_id=1, credit_lot_id=1, amount_delta=100)
    for n in (2, 3, 4):
        await ins("credit_history", id=n, member_id=1, user_credit_id=1)
        await ins("credit_lot_movement", credit_history_id=n, credit_lot_id=1, amount_delta=-10)

    await ins("product", id=1, code="p1", name="p", credit_price=10)
    await ins("member_product_purchase", id=1, member_id=1, product_id=1, credit_history_id=2,
              idempotency_key="buy", product_code="p1", product_name="p", credit_price=10,
              price_version=1, spent_paid_credit=10, spent_free_credit=0)
    await ins("shorts", id=1, character_id=1, media_id=1)
    await ins("member_shorts_entitlement", member_id=1, shorts_id=1, purchase_id=1)
    await ins("character_action", id=1, character_id=1, media_id=1, label="a")
    await ins("member_special_clip_entitlement", member_id=1, character_action_id=1,
              credit_history_id=3, idempotency_key="clip", credit_price=10,
              spent_paid_credit=10, spent_free_credit=0)
    await ins("character_photo", id=1, character_id=1, media_id=1, photo_key="k", scenario="s")
    await ins("member_photo_unlock", member_id=1, character_photo_id=1, spent_credit=10,
              credit_history_id=4)

    await ins("credit_package", id=1, paid_credit=100, price=1000)
    await ins("payment", member_id=1, credit_package_id=1)
    await ins("member_character", id=1, member_id=1, character_id=1)
    await ins("chatting_room", member_character_id=1, member_id=1, character_id=1)
    await ins("event_log", member_id=1, kind="test")


async def _count(db, table: str, where: str = "") -> int:
    return await db.scalar(text(f"SELECT count(*) FROM {table} {where}"))


async def test_member_with_credit_purchases_is_deleted_and_trade_records_kept(pg_factory):
    async with pg_factory() as db:
        await _seed(db)
        await db.commit()
    kept_before = {}
    async with pg_factory() as db:
        for table in KEPT:
            kept_before[table] = await _count(db, table)

    async with pg_factory() as db:
        assert await delete_me(db, 1) is True

    async with pg_factory() as db:
        assert await _count(db, "member") == 0
        for table in KEPT:
            assert await _count(db, table) == kept_before[table], table
        for table in ("credit_history", "member_product_purchase",
                      "member_special_clip_entitlement", "member_photo_unlock", "payment"):
            assert await _count(db, table, "WHERE member_id IS NOT NULL") == 0, table
        # 지갑은 지워지므로 원장·lot 은 지갑 끈도 비운다.
        assert await _count(db, "credit_history", "WHERE user_credit_id IS NOT NULL") == 0
        assert await _count(db, "credit_lot", "WHERE user_credit_id IS NOT NULL") == 0
        for table in GONE:
            assert await _count(db, table) == 0, table


async def test_deleting_unknown_member_returns_false(pg_factory):
    async with pg_factory() as db:
        assert await delete_me(db, 404) is False
