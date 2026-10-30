"""탈퇴는 회원(서비스 신원)만 지우고, 거래 당사자와 그 거래 기록은 남긴다(PostgreSQL).

sqlite 스위트는 FK 를 켜지 않아 `ondelete` 를 보지 못한다. 그래서 실제 DB 에서 본다.
보려는 것:
- 크레딧으로 상품·유료 특별행동·사진을 산 회원도 탈퇴된다.
- 거래 기록(결제·지갑·원장·lot·lot 이동·구매·쇼츠 권한·특별행동 권한·사진 해금·신고)은
  같은 당사자 번호를 가리킨 채 그대로 남는다.
- 남은 크레딧은 소멸로 원장에 적혀 지갑이 0 이 된다.
- 분쟁 대응에 쓸 연락처(이메일·소셜 계정)는 당사자 연락처로 남고, 나머지 회원 데이터는 지워진다.
"""

import pytest
from sqlalchemy import text

from app.db.base import Base
from app.services.member.delete import delete_me
from tests.integration.test_call_finalization_postgres import pg_factory as _pg_factory

pg_factory = _pg_factory
pytestmark = pytest.mark.asyncio

KEPT = (
    "party",
    "payment",
    "user_credit",
    "credit_lot",
    "member_product_purchase",
    "member_shorts_entitlement",
    "member_special_clip_entitlement",
    "member_photo_unlock",
    "content_report",
)
GONE = (
    "member",
    "member_social_auth",
    "member_character",
    "chatting_room",
    "event_log",
)


async def _ins(db, table: str, **values) -> None:
    await db.execute(Base.metadata.tables[table].insert().values(**values))


async def _seed(db) -> None:
    await _ins(db, "party", id=1)
    await _ins(db, "member", id=1, status="active", email="me@example.com")
    await _ins(db, "member_social_auth", member_id=1, social_type="google", social_account="sub-1")
    await _ins(db, "character", id=1)
    await _ins(db, "media", id=1, media_type="image")
    await _ins(db, "user_credit", id=1, party_id=1, paid_credit=60, free_credit=0, total_credit=60)
    await _ins(db, "credit_lot", id=1, user_credit_id=1, credit_type="paid",
               initial_amount=100, remaining_amount=60)
    # 충전 한 줄과 소비 세 줄(상품·특별행동·사진). 소비마다 lot 이동이 붙는다.
    await _ins(db, "credit_history", id=1, party_id=1, user_credit_id=1, change_amount=100)
    await _ins(db, "credit_lot_movement", credit_history_id=1, credit_lot_id=1, amount_delta=100)
    for n in (2, 3, 4):
        await _ins(db, "credit_history", id=n, party_id=1, user_credit_id=1, change_amount=-10)
        await _ins(db, "credit_lot_movement", credit_history_id=n, credit_lot_id=1, amount_delta=-10)

    await _ins(db, "product", id=1, code="p1", name="p", credit_price=10)
    await _ins(db, "member_product_purchase", id=1, party_id=1, product_id=1, credit_history_id=2,
               idempotency_key="buy", product_code="p1", product_name="p", credit_price=10,
               price_version=1, spent_paid_credit=10, spent_free_credit=0)
    await _ins(db, "shorts", id=1, character_id=1, media_id=1)
    await _ins(db, "member_shorts_entitlement", party_id=1, shorts_id=1, purchase_id=1)
    await _ins(db, "character_action", id=1, character_id=1, media_id=1, label="a")
    await _ins(db, "member_special_clip_entitlement", party_id=1, character_action_id=1,
               credit_history_id=3, idempotency_key="clip", credit_price=10,
               spent_paid_credit=10, spent_free_credit=0)
    await _ins(db, "character_photo", id=1, character_id=1, media_id=1, photo_key="k", scenario="s")
    await _ins(db, "member_photo_unlock", party_id=1, character_photo_id=1, spent_credit=10,
               credit_history_id=4)
    await _ins(db, "content_report", party_id=1, target_type="character", target_id=1,
               reason="other", status="pending")

    await _ins(db, "credit_package", id=1, paid_credit=100, price=1000)
    await _ins(db, "payment", party_id=1, credit_package_id=1, order_no="dk_1", status="PAID")
    await _ins(db, "member_character", id=1, member_id=1, character_id=1)
    await _ins(db, "chatting_room", member_character_id=1, member_id=1, character_id=1)
    await _ins(db, "event_log", member_id=1, kind="test")
    # 번호를 정해 넣었으니 탈퇴가 쓸 새 원장 번호가 겹치지 않게 시퀀스를 넘겨 둔다.
    await db.execute(text("SELECT setval(pg_get_serial_sequence('credit_history', 'id'), 4)"))


async def _count(db, table: str, where: str = "") -> int:
    return await db.scalar(text(f"SELECT count(*) FROM {table} {where}"))


async def test_withdrawal_keeps_the_party_and_its_trade_records(pg_factory):
    async with pg_factory() as db:
        await _seed(db)
        await db.commit()
    async with pg_factory() as db:
        kept_before = {table: await _count(db, table) for table in KEPT}

    async with pg_factory() as db:
        assert await delete_me(db, 1) is True

    async with pg_factory() as db:
        for table in GONE:
            assert await _count(db, table) == 0, table
        for table in KEPT:
            assert await _count(db, table) == kept_before[table], table
        for table in ("payment", "user_credit", "member_product_purchase",
                      "member_shorts_entitlement", "member_special_clip_entitlement",
                      "member_photo_unlock", "content_report"):
            assert await _count(db, table, "WHERE party_id <> 1") == 0, table

        # 남은 60 은 소멸 한 줄로 원장에 남고 지갑과 lot 은 0 이 된다.
        assert await _count(db, "credit_history") == 5
        forfeit = (await db.execute(text(
            "SELECT change_amount, paid_amount, reference_type FROM credit_history WHERE id > 4"
        ))).one()
        assert tuple(forfeit) == (-60, -60, "member_withdrawal")
        assert await db.scalar(text("SELECT total_credit FROM user_credit")) == 0
        assert await db.scalar(text("SELECT remaining_amount FROM credit_lot")) == 0
        assert await _count(db, "credit_lot_movement") == 5

        contact = (await db.execute(text(
            "SELECT email, social_accounts, withdrawn_at IS NOT NULL FROM party_contact "
            "WHERE party_id = 1"
        ))).one()
        assert contact[0] == "me@example.com"
        assert contact[1] == [{"type": "google", "account": "sub-1"}]
        assert contact[2] is True


async def test_member_without_credits_withdraws_without_a_ledger_line(pg_factory):
    async with pg_factory() as db:
        await _ins(db, "party", id=2)
        await _ins(db, "member", id=2, status="guest")
        await db.commit()

    async with pg_factory() as db:
        assert await delete_me(db, 2) is True

    async with pg_factory() as db:
        assert await _count(db, "member") == 0
        assert await _count(db, "party") == 1
        assert await _count(db, "credit_history") == 0
        assert await db.scalar(text("SELECT email FROM party_contact WHERE party_id = 2")) is None


async def test_deleting_unknown_member_returns_false(pg_factory):
    async with pg_factory() as db:
        assert await delete_me(db, 404) is False
        assert await _count(db, "party_contact") == 0
