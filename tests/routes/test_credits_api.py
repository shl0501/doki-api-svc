from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_package import CreditPackage
from app.models.credit.user_credit import UserCredit
from app.models.member.member import Member
from app.services.auth import create_access_token
from tests.app_settings_seed import set_app_setting


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def test_credit_balance(client, db):
    db.add(Member(id=1, status="active"))
    db.add(UserCredit(id=1, party_id=1, paid_credit=2000, free_credit=400, total_credit=2400))
    await db.flush()
    r = await client.get("/api/v1/members/me/credits", headers=_auth(1))
    assert r.status_code == 200
    assert r.json() == {"balance": 2400, "paid_credit": 2000, "free_credit": 400}


async def test_credit_balance_zero_when_no_row(client, db):
    db.add(Member(id=1, status="active"))
    await db.flush()
    r = await client.get("/api/v1/members/me/credits", headers=_auth(1))
    assert r.json()["balance"] == 0


async def test_packages_list(client, db):
    db.add(CreditPackage(id=1, paid_credit=300, bonus_credit=30, price=3300))
    await db.flush()
    r = await client.get("/api/v1/credits/packages")
    assert r.status_code == 200
    pkg = r.json()["packages"][0]
    assert pkg["credits"] == 330  # paid + bonus
    assert pkg["price"] == 3300


async def test_packages_list_hides_zero_price_placeholders(client, db):
    db.add(CreditPackage(id=1, paid_credit=100, bonus_credit=0, price=0))
    db.add(CreditPackage(id=2, paid_credit=100, bonus_credit=10, price=1000))
    await db.flush()

    r = await client.get("/api/v1/credits/packages")

    assert r.status_code == 200
    assert r.json() == {
        "packages": [{"id": 2, "credits": 110, "price": 1000, "currency": "KRW"}],
        # 국가 헤더가 없으면 KR 이다. 결제 키가 없는 테스트 환경이라 결제는 닫혀 있다.
        "country": "KR",
        "payment_method": "card",
        "payment_available": False,
        "free_access": False,
    }


async def test_packages_list_leaves_out_offer_only_packages(client, db):
    db.add(CreditPackage(id=5, paid_credit=100, bonus_credit=10, price=1000))
    db.add(
        CreditPackage(
            id=101, paid_credit=300, bonus_credit=30, price=2500, offer_code="preregister"
        )
    )
    await db.flush()

    r = await client.get("/api/v1/credits/packages")

    assert [p["id"] for p in r.json()["packages"]] == [5]


async def test_offer_packages_are_listed_cheapest_first(client, db):
    db.add(CreditPackage(id=5, paid_credit=100, bonus_credit=10, price=1000))
    db.add(
        CreditPackage(
            id=102, paid_credit=550, bonus_credit=80, price=4500, offer_code="preregister"
        )
    )
    db.add(
        CreditPackage(
            id=101, paid_credit=300, bonus_credit=30, price=2500, offer_code="preregister"
        )
    )
    db.add(
        CreditPackage(
            id=103, paid_credit=100, bonus_credit=0, price=0, offer_code="preregister"
        )
    )
    await db.flush()

    r = await client.get("/api/v1/credits/offers/preregister")

    assert r.status_code == 200
    assert r.json()["packages"] == [
        {"id": 101, "credits": 330, "price": 2500, "currency": "KRW"},
        {"id": 102, "credits": 630, "price": 4500, "currency": "KRW"},
    ]


async def test_offer_packages_are_empty_when_the_offer_is_closed(client, db):
    db.add(
        CreditPackage(
            id=101, paid_credit=300, bonus_credit=30, price=2500, offer_code="preregister"
        )
    )
    await db.flush()
    await set_app_setting(db, "promo.preregister.enabled", "false")

    r = await client.get("/api/v1/credits/offers/preregister")

    assert r.status_code == 200
    assert r.json()["packages"] == []


async def test_unknown_offer_is_404(client, db):
    r = await client.get("/api/v1/credits/offers/black-friday")
    assert r.status_code == 404


async def test_payments_history(client, db):
    db.add(Member(id=1, status="active"))
    db.add(UserCredit(id=1, party_id=1, paid_credit=100, free_credit=0, total_credit=100))
    db.add(CreditHistory(id=1, party_id=1, user_credit_id=1,
                         transaction_type="충전", change_amount=300))
    await db.flush()
    r = await client.get("/api/v1/members/me/payments", headers=_auth(1))
    assert r.status_code == 200
    row = r.json()["items"][0]
    assert row["transaction_type"] == "충전"
    assert row["change_amount"] == 300


async def test_credits_requires_auth(client, db):
    r = await client.get("/api/v1/members/me/credits")
    assert r.status_code == 401


async def test_user_credit_unique_per_member(db):
    import pytest
    from sqlalchemy.exc import IntegrityError
    from app.models.member.member import Member
    db.add(Member(id=1, status="active"))
    db.add(UserCredit(id=1, party_id=1, paid_credit=100, free_credit=0, total_credit=100))
    await db.flush()
    db.add(UserCredit(id=2, party_id=1, paid_credit=200, free_credit=0, total_credit=200))
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_payments_history_shows_when_purchased_credits_expire(client, db):
    """충전 내역은 유상 크레딧의 기한을 낸다. 크레딧이 나간 내역에는 기한이 없다."""
    from datetime import datetime, timezone

    from app.services.credit import grant_credits, spend_credits

    db.add(Member(id=1, status="active"))
    await db.flush()
    bought = datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc)
    await grant_credits(
        db, member_id=1, paid=100, bonus=10, bonus_expire_days=30,
        paid_expire_months=12, now=bought,
    )
    await spend_credits(db, member_id=1, amount=5, now=bought)
    await db.flush()

    r = await client.get("/api/v1/members/me/payments", headers=_auth(1))
    assert r.status_code == 200
    spent, charged = r.json()["items"]
    assert charged["transaction_type"] == "충전"
    assert (charged["paid_amount"], charged["free_amount"]) == (100, 10)
    assert charged["created_at"] is not None
    assert charged["expires_at"].startswith("2027-10-02T09:00:00"), (
        "무상 lot 의 기한(30일)을 유상 것 대신 냈다"
    )
    assert spent["change_amount"] == -5
    assert spent["expires_at"] is None


async def test_payments_history_shows_item_and_balance_after_each_row(client, db):
    """KG 포인트충전 입점조건: 충전·차감 내역마다 무엇인지와 잔여 크레딧이 보여야 하고 계산이 맞아야 한다."""
    from datetime import datetime, timezone

    from app.services.credit import grant_credits, spend_credits

    db.add(Member(id=1, status="active"))
    await db.flush()
    now = datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc)
    await grant_credits(
        db, member_id=1, paid=100, bonus=10, bonus_expire_days=30,
        paid_expire_months=12, now=now, reason="결제 적립: 크레딧 100",
    )
    await spend_credits(db, member_id=1, amount=30, now=now, reason="사진 해금: 응원석")
    await db.flush()

    r = await client.get("/api/v1/members/me/payments", headers=_auth(1))
    spent, charged = r.json()["items"]
    assert (charged["description"], charged["balance_after"]) == ("결제 적립: 크레딧 100", 110)
    assert (spent["description"], spent["balance_after"]) == ("사진 해금: 응원석", 80)
