"""심사용 로그인 — 설정이 없으면 닫히고, 들어온 계정은 본인인증을 마친 성인이다."""

import hashlib

import pytest

from app.config import get_settings

PASSWORD = "review-pass-for-tests"


@pytest.fixture
def review_account(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "review_login_id", "kg-review", raising=False)
    monkeypatch.setattr(
        settings, "review_login_password_sha256", hashlib.sha256(PASSWORD.encode()).hexdigest(), raising=False
    )


async def test_closed_when_not_configured(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "review_login_id", "", raising=False)
    monkeypatch.setattr(settings, "review_login_password_sha256", "", raising=False)
    r = await client.post("/api/v1/auth/review", json={"login_id": "", "password": "x"})
    assert r.status_code in (404, 422)
    r = await client.post("/api/v1/auth/review", json={"login_id": "kg-review", "password": PASSWORD})
    assert r.status_code == 404


async def test_wrong_password_is_rejected(client, review_account):
    r = await client.post("/api/v1/auth/review", json={"login_id": "kg-review", "password": "nope"})
    assert r.status_code == 401
    r = await client.post("/api/v1/auth/review", json={"login_id": "other", "password": PASSWORD})
    assert r.status_code == 401


async def test_review_member_is_a_verified_adult_and_reuses_one_account(client, db, review_account):
    from app.services.content_access import viewer_is_adult

    first = await client.post("/api/v1/auth/review", json={"login_id": "kg-review", "password": PASSWORD})
    assert first.status_code == 200, first.text
    member_id = first.json()["member"]["id"]
    assert await viewer_is_adult(db, member_id), "심사 계정이 결제 전 본인인증에 막힌다"

    again = await client.post("/api/v1/auth/review", json={"login_id": "kg-review", "password": PASSWORD})
    assert again.json()["member"]["id"] == member_id
    assert again.json()["is_new_user"] is False


async def _login(client):
    r = await client.post("/api/v1/auth/review", json={"login_id": "kg-review", "password": PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()


async def _all_rated_catalog(db):
    """전체 이용가 상품 셋(30·50·90 크레딧)과 성인 상품 하나(10 크레딧 — 가장 싸지만 사면 안 된다)."""
    from app.models.character.character import Character
    from app.models.credit.product import Product, ProductShorts
    from app.models.media.media import Media
    from app.models.shorts.shorts import Shorts

    db.add(Character(id=1, is_active=True, name="이서연"))
    db.add(Character(id=2, is_active=True, name="성인 캐릭터", audience_rating="ADULT"))
    for i, (character_id, price, caption) in enumerate(
        [(1, 50, "비 오는 날 우산 같이 쓰기\n#데이트"), (1, 30, None), (1, 90, "비싼 편"), (2, 10, "성인 편")],
        start=1,
    ):
        db.add(Media(id=i, media_type="video"))
        db.add(Shorts(id=10 + i, character_id=character_id, media_id=i, access_tier="paid", caption=caption))
        product = Product(
            code=f"shorts-{i}", product_type="shorts", name=f"쇼츠 #abc{i:05d} (캐릭터 {character_id})",
            credit_price=price, price_version=1, is_active=True,
        )
        db.add(product)
        await db.flush()
        db.add(ProductShorts(product_id=product.id, shorts_id=10 + i, is_primary_offer=True))
    await db.commit()


async def test_review_account_gets_credit_history_once(client, db, review_account):
    from sqlalchemy import select

    from app.models.credit.credit_history import CreditHistory
    from app.models.credit.credit_lot import CreditLot
    from app.models.credit.product import MemberProductPurchase, MemberShortsEntitlement
    from app.models.credit.payment import Payment
    from app.models.credit.user_credit import UserCredit

    await _all_rated_catalog(db)
    first = await _login(client)
    await _login(client)  # 다시 들어와도 내역은 한 번만
    member_id = first["member"]["id"]
    headers = {"Authorization": f"Bearer {first['access_token']}"}

    rows = list(await db.scalars(select(CreditHistory).where(CreditHistory.member_id == member_id).order_by(CreditHistory.id)))
    assert [(r.transaction_type, r.change_amount, r.paid_amount) for r in rows] == [
        ("충전", 300, 0),
        ("사용", -30, 0),
        ("사용", -50, 0),
    ]
    # 돈을 받은 적이 없다 — 결제 행이 없고 유상 잔액도 0 이다.
    assert list(await db.scalars(select(Payment))) == []
    wallet = await db.scalar(select(UserCredit).where(UserCredit.user_id == member_id))
    assert (wallet.paid_credit, wallet.free_credit, wallet.total_credit) == (0, 220, 220)
    lots = list(await db.scalars(select(CreditLot).where(CreditLot.user_credit_id == wallet.id)))
    assert sum(lot.remaining_amount for lot in lots) == 220
    # 실제 구매 경로로 샀다 — 구매 기록과 숏츠 권한이 있다. 성인 상품은 사지 않는다.
    purchases = list(await db.scalars(select(MemberProductPurchase).where(MemberProductPurchase.member_id == member_id)))
    assert sorted(p.credit_price for p in purchases) == [30, 50]
    owned = set(await db.scalars(select(MemberShortsEntitlement.shorts_id).where(MemberShortsEntitlement.member_id == member_id)))
    assert owned == {11, 12}

    listed = (await client.get("/api/v1/members/me/payments", headers=headers)).json()["items"]
    assert [(i["description"], i["change_amount"], i["balance_after"]) for i in listed] == [
        ("숏츠 구매: 비 오는 날 우산 같이 쓰기 (이서연)", -50, 220),
        ("숏츠 구매 (이서연)", -30, 270),
        ("크레딧 충전 300개", 300, 300),
    ]
    balance = (await client.get("/api/v1/members/me/credits", headers=headers)).json()
    assert balance["balance"] == 220


async def test_review_account_history_without_products_falls_back(client, db, review_account):
    first = await _login(client)
    headers = {"Authorization": f"Bearer {first['access_token']}"}
    listed = (await client.get("/api/v1/members/me/payments", headers=headers)).json()["items"]
    assert [(i["transaction_type"], i["description"], i["change_amount"], i["balance_after"]) for i in listed] == [
        ("사용", "숏츠 구매", -30, 220),
        ("사용", "숏츠 구매", -50, 250),
        ("충전", "크레딧 충전 300개", 300, 300),
    ]


async def test_review_account_with_prior_history_still_gets_seed(client, db, review_account):
    """가입 보너스 같은 다른 내역이 먼저 있어도 예시 충전·사용은 채운다(한 번만)."""
    from app.api.routes.auth_review import REVIEW_SOCIAL_TYPE
    from app.services.member import get_or_create_social_member
    from app.services.credit.ledger import grant_credits

    member, _ = await get_or_create_social_member(
        db, social_type=REVIEW_SOCIAL_TYPE, social_id="kg-review", email=None, nickname="심사 계정"
    )
    await grant_credits(db, member_id=member.id, paid=0, bonus=10, reason="다른 지급")
    await db.commit()

    for _ in range(2):
        logged_in = await _login(client)
    headers = {"Authorization": f"Bearer {logged_in['access_token']}"}
    listed = (await client.get("/api/v1/members/me/payments", headers=headers)).json()["items"]
    descriptions = [i["description"] for i in listed]
    assert descriptions.count("크레딧 충전 300개") == 1
    assert "다른 지급" in descriptions
    assert len(listed) == 4
