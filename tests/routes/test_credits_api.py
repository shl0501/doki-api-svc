from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_package import CreditPackage
from app.models.credit.user_credit import UserCredit
from app.models.member.member import Member
from app.services.auth import create_access_token


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def test_credit_balance(client, db):
    db.add(Member(id=1, status="active"))
    db.add(UserCredit(id=1, user_id=1, paid_credit=2000, free_credit=400, total_credit=2400))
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
        "packages": [{"id": 2, "credits": 110, "price": 1000, "currency": "KRW"}]
    }


async def test_payments_history(client, db):
    db.add(Member(id=1, status="active"))
    db.add(UserCredit(id=1, user_id=1, paid_credit=100, free_credit=0, total_credit=100))
    db.add(CreditHistory(id=1, member_id=1, user_credit_id=1,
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
    db.add(UserCredit(id=1, user_id=1, paid_credit=100, free_credit=0, total_credit=100))
    await db.flush()
    db.add(UserCredit(id=2, user_id=1, paid_credit=200, free_credit=0, total_credit=200))
    with pytest.raises(IntegrityError):
        await db.flush()
