from sqlalchemy import func, select

from app.models.credit.credit_package import CreditPackage
from app.models.credit.payment import Payment
from app.models.member.member import Member
from app.models.observability.event_log import EventLog
from app.services.member.delete import delete_me


async def test_delete_member_separates_payment_and_removes_event_log(db):
    member = Member(id=1, status="active", email="delete@example.com")
    package = CreditPackage(id=1, paid_credit=100, bonus_credit=0, price=1100)
    db.add_all([member, package])
    await db.flush()
    payment = Payment(
        member_id=1,
        credit_package_id=1,
        order_no="order-1",
        provider="apple",
        provider_payment_id="transaction-1",
        status="paid",
        currency="KRW",
        amount=1100,
    )
    db.add_all(
        [
            payment,
            EventLog(kind="chat.turn", member_id=1, detail={"request_id": "test"}),
        ]
    )
    await db.commit()

    assert await delete_me(db, 1) is True

    assert await db.get(Member, 1) is None
    retained = await db.scalar(select(Payment).where(Payment.order_no == "order-1"))
    assert retained is not None
    assert retained.member_id is None
    assert await db.scalar(
        select(func.count(EventLog.id)).where(EventLog.member_id == 1)
    ) == 0
