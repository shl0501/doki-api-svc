from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models.character.character import Character
from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_lot import CreditLot
from app.models.credit.credit_lot_movement import CreditLotMovement
from app.models.credit.product import (
    MemberProductPurchase,
    MemberShortsEntitlement,
    Product,
    ProductShorts,
)
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.member.member import Member
from app.models.shorts.shorts import Shorts
from app.services.auth import create_access_token
from app.services.credit.commerce import purchase_product, refund_product_purchase
from app.services.credit.ledger import grant_credits


def _auth(member_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def _catalog(db, *, price: int = 70) -> Product:
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, is_active=True, name="Vivian"))
    db.add(Media(id=1, media_type="video"))
    db.add(
        Shorts(
            id=10,
            character_id=1,
            media_id=1,
            access_tier="paid",
            unlock_cost=price,
        )
    )
    db.add(FileStore(media_id=1, variant_type="original", key="paid/original.mp4", size_byte=1))
    product = Product(
        code="shorts-vivian-10",
        product_type="shorts",
        name="비비안 쇼츠",
        credit_price=price,
        price_version=1,
        is_active=True,
    )
    db.add(product)
    await db.flush()
    db.add(ProductShorts(product_id=product.id, shorts_id=10, is_primary_offer=True))
    await db.flush()
    return product


async def test_purchase_spends_free_first_and_replay_is_idempotent(client, db):
    product = await _catalog(db)
    await grant_credits(db, member_id=1, paid=100, bonus=50)
    await db.commit()
    headers = {**_auth(1), "Idempotency-Key": "buy-shorts-10"}

    first = await client.post(
        f"/api/v1/products/{product.id}/purchase",
        headers=headers,
        json={"expected_credit_price": 70, "expected_price_version": 1},
    )
    assert first.status_code == 200
    assert first.json()["spent_free_credit"] == 50
    assert first.json()["spent_paid_credit"] == 20
    assert first.json()["balance"] == 80
    assert first.json()["already_purchased"] is False

    replay = await client.post(
        f"/api/v1/products/{product.id}/purchase",
        headers=headers,
        json={"expected_credit_price": 70, "expected_price_version": 1},
    )
    assert replay.status_code == 200
    assert replay.json()["purchase_id"] == first.json()["purchase_id"]
    assert replay.json()["already_purchased"] is True
    assert len(list(await db.scalars(select(MemberProductPurchase)))) == 1
    assert len(list(await db.scalars(select(MemberShortsEntitlement)))) == 1
    # 결제 내역 문구는 사람이 읽는 제목과 캐릭터 이름으로 적는다.
    spend = await db.scalar(select(CreditHistory).where(CreditHistory.transaction_type == "사용"))
    assert spend.reason == "숏츠 구매: 비비안 쇼츠 (Vivian)"


async def test_adult_product_requires_verified_adult_before_spending_credit(client, db):
    product = await _catalog(db)
    character = await db.get(Character, 1)
    character.audience_rating = "ADULT"
    await grant_credits(db, member_id=1, paid=100, bonus=0)
    await db.commit()

    # 성인 상품 구매는 웹 전용 흐름 — 인증 축을 검증하려면 웹 표식을 싣는다.
    response = await client.post(
        f"/api/v1/products/{product.id}/purchase",
        headers={**_auth(1), "X-Client-Platform": "web", "Idempotency-Key": "adult-shorts-10"},
        json={"expected_credit_price": 70, "expected_price_version": 1},
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"
    assert len(list(await db.scalars(select(MemberProductPurchase)))) == 0


async def test_stale_price_and_insufficient_balance_do_not_partially_write(client, db):
    product = await _catalog(db, price=90)
    product_id = product.id
    await grant_credits(db, member_id=1, paid=20, bonus=0)
    await db.commit()

    stale = await client.post(
        f"/api/v1/products/{product_id}/purchase",
        headers={**_auth(1), "Idempotency-Key": "stale-price-1"},
        json={"expected_credit_price": 70, "expected_price_version": 1},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "PRICE_CHANGED"

    short = await client.post(
        f"/api/v1/products/{product_id}/purchase",
        headers={**_auth(1), "Idempotency-Key": "not-enough-1"},
        json={"expected_credit_price": 90, "expected_price_version": 1},
    )
    assert short.status_code == 402
    assert short.json()["detail"] == {
        "code": "INSUFFICIENT_CREDIT",
        "required": 90,
        "available": 20,
    }
    assert list(await db.scalars(select(MemberProductPurchase))) == []
    balance = (await client.get("/api/v1/members/me/credits", headers=_auth(1))).json()
    assert balance["balance"] == 20


async def test_paid_shorts_url_is_server_locked_until_entitled(client, db):
    product = await _catalog(db, price=30)
    await grant_credits(db, member_id=1, paid=30, bonus=0)
    await db.commit()

    locked = (await client.get("/api/v1/shorts")).json()["shorts"][0]
    assert locked["locked"] is True
    assert locked["video_url"] is None
    assert locked["variants"] == {}
    assert locked["product_id"] == product.id
    assert locked["unlock_cost"] == 30

    await client.post(
        f"/api/v1/products/{product.id}/purchase",
        headers={**_auth(1), "Idempotency-Key": "unlock-url-1"},
        json={"expected_credit_price": 30, "expected_price_version": 1},
    )
    unlocked = (
        await client.get("/api/v1/shorts", headers=_auth(1))
    ).json()["shorts"][0]
    assert unlocked["locked"] is False
    assert unlocked["unlocked"] is True
    assert unlocked["video_url"].endswith("paid/original.mp4")


async def test_expired_free_credit_cannot_be_spent_and_refund_keeps_original_expiry(db):
    product = await _catalog(db, price=60)
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    await grant_credits(
        db, member_id=1, paid=50, bonus=30, bonus_expire_days=1, now=base
    )
    await db.commit()

    # 만료 뒤에는 무료 30이 먼저 소멸한다. 유료 50뿐이어서 60짜리 구매는 실패한다.
    from app.services.credit.ledger import InsufficientCredit

    try:
        await purchase_product(
            db,
            member_id=1,
            product_id=product.id,
            idempotency_key="expired-free-1",
            expected_credit_price=60,
            expected_price_version=1,
            now=base + timedelta(days=2),
        )
    except InsufficientCredit as exc:
        assert exc.available == 50
    else:
        raise AssertionError("expired free credits must not be spendable")
    await db.rollback()

    # 다른 회원이 유효한 무료 크레딧으로 구매 후 만료 뒤 환불하면, 만료된
    # 무료 몫은 새 크레딧처럼 되살아나지 않는다.
    product = await db.scalar(select(Product).where(Product.code == "shorts-vivian-10"))
    db.add(Member(id=2, status="active"))
    await db.flush()
    await grant_credits(db, member_id=2, paid=50, bonus=30, bonus_expire_days=1, now=base)
    result = await purchase_product(
        db,
        member_id=2,
        product_id=product.id,
        idempotency_key="refund-expiry-1",
        expected_credit_price=60,
        expected_price_version=1,
        now=base,
    )
    purchase_id = result.purchase.id
    await db.commit()

    purchase, restored = await refund_product_purchase(
        db,
        member_id=2,
        purchase_id=purchase_id,
        reason="테스트 환불",
        now=base + timedelta(days=2),
    )
    await db.commit()
    assert purchase.status == "REFUNDED"
    assert restored == 30  # 소비한 무료 30은 만료, 소비한 유료 30만 복원
    wallet = result.wallet
    await db.refresh(wallet)
    assert wallet.paid_credit == 50
    assert wallet.free_credit == 0
    assert wallet.total_credit == 50


async def test_lot_movements_make_purchase_auditable(db):
    product = await _catalog(db, price=40)
    await grant_credits(db, member_id=1, paid=20, bonus=30)
    result = await purchase_product(
        db,
        member_id=1,
        product_id=product.id,
        idempotency_key="audit-lots-1",
        expected_credit_price=40,
        expected_price_version=1,
    )
    history = await db.get(CreditHistory, result.purchase.credit_history_id)
    movements = list(
        await db.scalars(
            select(CreditLotMovement)
            .where(CreditLotMovement.credit_history_id == history.id)
            .order_by(CreditLotMovement.id)
        )
    )
    assert history.change_amount == -40
    assert history.free_amount == -30
    assert history.paid_amount == -10
    assert sum(m.amount_delta for m in movements) == -40
    lots = {lot.id: lot for lot in await db.scalars(select(CreditLot))}
    assert {lots[m.credit_lot_id].credit_type for m in movements} == {"free", "paid"}


async def test_refunded_content_can_be_purchased_again(db):
    product = await _catalog(db, price=20)
    await grant_credits(db, member_id=1, paid=40, bonus=0)
    first = await purchase_product(
        db,
        member_id=1,
        product_id=product.id,
        idempotency_key="first-purchase-1",
        expected_credit_price=20,
        expected_price_version=1,
    )
    await refund_product_purchase(
        db,
        member_id=1,
        purchase_id=first.purchase.id,
        reason="재구매 테스트",
    )
    second = await purchase_product(
        db,
        member_id=1,
        product_id=product.id,
        idempotency_key="second-purchase-1",
        expected_credit_price=20,
        expected_price_version=1,
    )
    entitlement = await db.scalar(
        select(MemberShortsEntitlement).where(
            MemberShortsEntitlement.member_id == 1,
            MemberShortsEntitlement.shorts_id == 10,
        )
    )
    assert second.purchase.id != first.purchase.id
    assert entitlement.purchase_id == second.purchase.id
    assert entitlement.revoked_at is None


async def test_free_credit_with_nearest_expiry_is_spent_first(db):
    product = await _catalog(db, price=15)
    base = datetime(2026, 1, 1, tzinfo=timezone.utc)
    await grant_credits(
        db, member_id=1, paid=0, bonus=20, bonus_expire_days=30, now=base
    )
    await grant_credits(
        db, member_id=1, paid=0, bonus=20, bonus_expire_days=5, now=base
    )
    lots = list(
        await db.scalars(
            select(CreditLot)
            .where(CreditLot.credit_type == "free")
            .order_by(CreditLot.expires_at)
        )
    )

    await purchase_product(
        db,
        member_id=1,
        product_id=product.id,
        idempotency_key="nearest-expiry-1",
        expected_credit_price=15,
        expected_price_version=1,
        now=base,
    )
    assert lots[0].remaining_amount == 5
    assert lots[1].remaining_amount == 20
