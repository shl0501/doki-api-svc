"""관리자 강제 취소 창구.

여기서 보려는 것은 "취소가 되는가"가 아니라 **평소 가드를 정확히 어디까지 넘기는가**,
그리고 **넘긴 흔적이 남는가**이다. 이 창구는 남의 결제를 크레딧 잔액과 무관하게
취소할 수 있으므로, 열쇠가 헐거우면 그대로 사고다.

대역·픽스처는 회원 창구 테스트(`test_payments_api.py`)의 것을 그대로 쓴다 — 결제
준비·승인 흐름을 다시 짜면 두 파일이 갈린다.
"""

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models.credit.payment import Payment
from app.models.credit.user_credit import UserCredit
from app.services.credit import get_balance
from tests.routes.test_payments_api import (  # noqa: F401 — 픽스처를 끌어온다
    _auth,
    _paid_payload,
    _prepare,
    _seed,
    portone_settings,
    stub,
)

ADMIN_TOKEN = "admin-token-for-tests"


@pytest.fixture(autouse=True)
def admin_token(monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_token", ADMIN_TOKEN, raising=False)


def _admin():
    return {"X-Admin-Token": ADMIN_TOKEN}


async def _paid_order(client, db, stub, *, mid=1):
    await _seed(db, price=3300, paid=300, bonus=30, mid=mid)
    order_id = await _prepare(client, stub, mid=mid)
    stub.payments[order_id] = _paid_payload(order_id=order_id, amount=3300)
    response = await client.post(
        f"/api/v1/payments/{order_id}/complete", headers=_auth(mid)
    )
    assert response.status_code == 200, response.text
    return order_id


async def _spend(db, mid, amount):
    """`amount` 만큼 이미 썼다고 둔다 — 회원 창구가 막히는 상태를 만든다."""
    row = await db.scalar(select(UserCredit).where(UserCredit.user_id == mid))
    row.paid_credit = int(row.paid_credit or 0) - amount
    row.total_credit = int(row.total_credit or 0) - amount
    await db.commit()


# ── 열쇠 ──────────────────────────────────────────────────────────


async def test_without_token_it_is_closed(client, db, stub):
    order_id = await _paid_order(client, db, stub)

    response = await client.post(
        f"/api/v1/admin/payments/{order_id}/cancel",
        json={"reason": "고객센터 환불", "actor": "ops:sanghyeon"},
    )
    assert response.status_code == 401
    assert not any(c[0] == "cancel" for c in stub.calls), "환불을 걸어 버렸다"


async def test_wrong_token_is_rejected(client, db, stub):
    order_id = await _paid_order(client, db, stub)

    response = await client.post(
        f"/api/v1/admin/payments/{order_id}/cancel",
        json={"reason": "고객센터 환불", "actor": "ops:sanghyeon"},
        headers={"X-Admin-Token": ADMIN_TOKEN + "x"},
    )
    assert response.status_code == 401
    assert not any(c[0] == "cancel" for c in stub.calls)


async def test_unset_token_closes_the_door(client, db, stub, monkeypatch):
    """설정을 안 한 환경에서 헤더를 비워 보내면 우연히 열리면 안 된다."""
    monkeypatch.setattr(get_settings(), "admin_api_token", "", raising=False)
    order_id = await _paid_order(client, db, stub)

    for headers in ({}, {"X-Admin-Token": ""}):
        response = await client.post(
            f"/api/v1/admin/payments/{order_id}/cancel",
            json={"reason": "고객센터 환불", "actor": "ops:sanghyeon"},
            headers=headers,
        )
        assert response.status_code == 401, headers
    assert not any(c[0] == "cancel" for c in stub.calls)


async def test_actor_is_required(client, db, stub):
    """사유만 있고 사람이 없으면 나중에 물어볼 곳이 없다."""
    order_id = await _paid_order(client, db, stub)

    response = await client.post(
        f"/api/v1/admin/payments/{order_id}/cancel",
        json={"reason": "고객센터 환불"},
        headers=_admin(),
    )
    assert response.status_code == 422
    assert not any(c[0] == "cancel" for c in stub.calls)


# ── 넘기는 가드 ────────────────────────────────────────────────────


async def test_it_cancels_even_when_credits_were_spent(client, db, stub):
    """이 창구가 존재하는 이유. 회원 창구는 같은 상태에서 409 로 막힌다."""
    order_id = await _paid_order(client, db, stub)
    await _spend(db, 1, 100)

    blocked = await client.post(
        f"/api/v1/payments/{order_id}/cancel",
        json={"reason": "단순 변심"},
        headers=_auth(1),
    )
    assert blocked.status_code == 409, "회원 창구가 열려 있으면 이 테스트가 무의미하다"

    response = await client.post(
        f"/api/v1/admin/payments/{order_id}/cancel",
        json={"reason": "웹훅 유실 보상", "actor": "ops:sanghyeon"},
        headers=_admin(),
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "CANCELLED"
    assert any(c[0] == "cancel" for c in stub.calls), "환불을 걸지 않았다"

    # 230개만 남아 있었으므로 330개를 회수하려 해도 0 에서 멈춘다. 차액 100개는
    # 회사 손실로 남는다 — 그 판단을 사람이 한 것이므로 여기서 막지 않는다.
    total, _, _ = await get_balance(db, 1)
    assert total == 0


async def test_it_cancels_someone_elses_order(client, db, stub):
    """소유자를 보지 않는다 — 고객센터는 남의 결제를 처리한다."""
    order_id = await _paid_order(client, db, stub, mid=1)

    response = await client.post(
        f"/api/v1/admin/payments/{order_id}/cancel",
        json={"reason": "카드사 이의제기", "actor": "ops:sanghyeon"},
        headers=_admin(),
    )
    assert response.status_code == 200, response.text


async def test_missing_order_is_404(client, db, stub):
    await _seed(db)
    response = await client.post(
        "/api/v1/admin/payments/no-such-order/cancel",
        json={"reason": "오타", "actor": "ops:sanghyeon"},
        headers=_admin(),
    )
    assert response.status_code == 404


# ── 흔적 ──────────────────────────────────────────────────────────


async def test_it_records_who_and_why(client, db, stub):
    order_id = await _paid_order(client, db, stub)

    await client.post(
        f"/api/v1/admin/payments/{order_id}/cancel",
        json={"reason": "웹훅 유실 보상", "actor": "ops:sanghyeon"},
        headers=_admin(),
    )

    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    assert payment.cancelled_by == "ops:sanghyeon"
    assert payment.cancel_reason == "웹훅 유실 보상"


async def test_member_cancel_leaves_cancelled_by_empty(client, db, stub):
    """`cancelled_by` 가 비어 있다는 것이 "평소 가드를 통과한 취소"의 표시다."""
    order_id = await _paid_order(client, db, stub)

    response = await client.post(
        f"/api/v1/payments/{order_id}/cancel",
        json={"reason": "단순 변심"},
        headers=_auth(1),
    )
    assert response.status_code == 200

    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    assert payment.cancelled_by is None
    assert payment.cancel_reason == "단순 변심"


async def test_partial_cancel_still_records_the_actor(client, db, stub):
    order_id = await _paid_order(client, db, stub)

    response = await client.post(
        f"/api/v1/admin/payments/{order_id}/cancel",
        json={"reason": "부분 보상", "cancel_amount": 1100, "actor": "ops:sanghyeon"},
        headers=_admin(),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "PARTIAL_CANCELLED"

    payment = await db.scalar(select(Payment).where(Payment.order_no == order_id))
    assert payment.cancelled_by == "ops:sanghyeon"
