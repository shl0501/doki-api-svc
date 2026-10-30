"""주문 준비 — 결제창을 띄우기 전에 서버가 먼저 주문을 확정한다.

## 왜 클라이언트가 금액을 정하지 않는가

결제창은 브라우저·앱에서 뜨고, 거기 들어가는 금액은 사용자가 고칠 수 있는 값이다.
클라이언트가 보낸 금액을 그대로 믿으면 3,300원짜리를 100원에 살 수 있다.

그래서 클라이언트는 **패키지 id 만** 보낸다. 금액은 서버가 `credit_package` 에서
읽어 `payment` 행에 박아 두고, 결제가 끝난 뒤 포트원에 물어본 금액이 그 값과 다르면
크레딧을 주지 않는다. 주문번호도 서버가 만든다 — 클라이언트가 만들면 남의 주문번호를
찍어 보내 남의 결제를 가로챌 수 있다.

적립할 크레딧 수도 이때 함께 박는다. 패키지 구성이 나중에 바뀌어도 이 주문은
팔았을 때의 구성으로 적립·환불된다.

## order_no 가 곧 포트원 paymentId 다

포트원 V2 는 결제 식별자(`paymentId`)를 **가맹점이 만들어** 결제창에 넘긴다.
나이스페이처럼 PG 가 발급한 tid 를 우리 주문번호와 짝지어 둘 필요가 없다. 그래서
`order_no` 를 그대로 `paymentId` 로 쓴다 — 표를 하나 더 두지 않고, 조회·취소·웹훅이
전부 같은 키로 붙는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.credit.credit_package import CreditPackage
from app.models.credit.payment import PAYMENT_READY, Payment

PROVIDER_PORTONE = "portone"
CURRENCY_KRW = "KRW"

#: 포트원 paymentId 는 6~64자이고 영문·숫자·일부 기호만 쓸 수 있다.
#: 접두사 3 + uuid4 32 = 35자로 넉넉하다. 무작위로 만드는 이유는 순번이면 남의
#: 주문번호를 추측해 조회·취소를 시도할 수 있기 때문이다.
ORDER_PREFIX = "dk_"


def new_order_no() -> str:
    return f"{ORDER_PREFIX}{uuid4().hex}"


def goods_name_for(package: CreditPackage, *, overseas: bool = False) -> str:
    """결제창과 카드 명세서에 찍히는 이름(포트원 `orderName`).

    해외(PayPal) 결제는 PayPal 화면과 구매자 메일에 이 이름이 그대로 보이므로 영어로 쓴다.
    """
    total = int(package.paid_credit or 0) + int(package.bonus_credit or 0)
    if overseas:
        return f"{total} Credits"
    return f"크레딧 {total}개"


async def get_package(db: AsyncSession, package_id: int) -> CreditPackage | None:
    return await db.scalar(select(CreditPackage).where(CreditPackage.id == package_id))


async def create_order(
    db: AsyncSession,
    *,
    member_id: int,
    package: CreditPackage,
    billing_key_id: int | None = None,
    status: str = PAYMENT_READY,
    idempotency_key: str | None = None,
    expires_at: datetime | None = None,
    amount: int | None = None,
    currency: str = CURRENCY_KRW,
    goods_name: str | None = None,
    provider: str = PROVIDER_PORTONE,
) -> Payment:
    """주문 snapshot 행을 만든다. 아직 포트원에는 아무것도 없다.

    `amount` 는 `currency` 의 **최소 단위 정수**다(KRW 원, USD 센트, JPY 엔 —
    `region.py` 참고). 비우면 상품의 원화 가격을 쓴다. 해외 결제는 호출자가 지역
    가격표에서 정한 금액과 통화를 넘긴다.

    커밋하지 않는다 — 호출한 라우트가 커밋한다.
    """
    price = int(package.price or 0) if amount is None else int(amount)
    if price <= 0:
        raise ValueError(f"credit_package {package.id} has no price")

    payment = Payment(
        party_id=member_id,
        credit_package_id=package.id,
        order_no=new_order_no(),
        provider=provider,
        status=status,
        idempotency_key=idempotency_key,
        expires_at=expires_at,
        currency=currency,
        amount=price,
        goods_name=goods_name or goods_name_for(package),
        billing_key_id=billing_key_id,
        granted_paid_credit=int(package.paid_credit or 0),
        granted_bonus_credit=int(package.bonus_credit or 0),
    )
    db.add(payment)
    await db.flush()
    return payment


async def get_order(
    db: AsyncSession, order_no: str, *, lock: bool = False, fresh: bool = False
) -> Payment | None:
    """주문번호(=paymentId)로 찾는다. `lock=True` 면 행을 잠그고 **DB 값으로 다시 읽는다**.
    `fresh=True` 는 잠그지 않고 DB 값으로만 다시 읽는다(전이에 진 뒤 현재 상태를 볼 때).

    세션은 `expire_on_commit=False` 라 commit 뒤에도 객체가 identity map 에 남는다.
    보통의 SELECT 는 이미 들고 있는 객체의 속성을 덮어쓰지 않으므로, "잠금을 기다린
    뒤 상태를 본다"는 코드가 잠금 전에 읽어 둔 낡은 값을 보게 된다(2026-10-13 사고 —
    웹훅이 먼저 PAID 로 만들었는데 확정 경로가 READY 로 보고 다시 적립하려다 실패해
    결제를 취소했다). 잠근 읽기는 항상 `populate_existing` 으로 DB 값을 가져온다.

    상태 전이 자체는 이 함수로 읽고 비교해서 하지 않는다 — `transition()` 을 쓴다.
    """
    stmt = select(Payment).where(Payment.order_no == order_no)
    if lock:
        stmt = stmt.with_for_update()
    if lock or fresh:
        stmt = stmt.execution_options(populate_existing=True)
    return await db.scalar(stmt)


async def transition(
    db: AsyncSession,
    *,
    order_no: str,
    to: str,
    from_statuses: Sequence[str],
    where: Sequence[ColumnElement[bool]] = (),
    **values: Any,
) -> Payment | None:
    """상태 전이를 **조건부 UPDATE 한 문장**으로 한다(compare-and-set).

    `status IN from_statuses` 인 행만 `to` 로 바꾼다. `where` 는 상태와 함께 대조할
    조건이다(준비 임대 표시·기한 등). 바뀐 행이 하나면 이긴 것이고
    DB 값으로 다시 읽은 `Payment` 를 낸다. 0 이면 다른 경로(웹훅·확정·취소)가 먼저
    옮긴 것이라 `None` 을 낸다 — 호출자는 그때 **아무것도 적립·취소하지 않는다**.

    읽고 → 파이썬에서 비교하고 → 대입하는 방식은 읽은 객체가 신선하다는 가정에 기대고,
    그 가정은 commit 을 거친 세션에서 공짜로 오지 않는다. UPDATE 의 WHERE 는 DB 가
    잠금 아래서 평가하므로 두 경로가 동시에 와도 하나만 통과한다.
    """
    if not from_statuses:
        raise ValueError("from_statuses must not be empty")
    values = _with_previous_call_names(values)
    result = await db.execute(
        update(Payment)
        .where(
            Payment.order_no == order_no,
            Payment.status.in_(list(from_statuses)),
            *where,
        )
        .values(status=to, **values)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        return None
    return await db.scalar(
        select(Payment)
        .where(Payment.order_no == order_no)
        .execution_options(populate_existing=True)
    )


async def get_member_order(
    db: AsyncSession, *, member_id: int, order_no: str
) -> Payment | None:
    """남의 주문을 조회·취소하지 못하게 소유자까지 함께 건다."""
    return await db.scalar(
        select(Payment).where(Payment.order_no == order_no, Payment.party_id == member_id)
    )


# ── 멱등 키 주문과 외부 호출 임대 ───────────────────────────────────
#
# 결제사에 거는 호출(포트원 사전등록·PayPal 주문 생성·빌링키 결제)은 DB 와 원자적으로
# 묶을 수 없다. 그래서 세 호출이 같은 규칙을 지난다.
#
# 1. 주문은 회원 범위 멱등 키 하나에 하나다(`uq_payment_member_idempotency_key`).
#    같은 키 재요청은 새 주문을 만들지 않고 그 주문으로 모인다.
# 2. 외부 호출은 임대(`provider_call_holder`·`provider_call_held_until`)를 조건부
#    UPDATE 로 잡은 요청만 건다. 임대는 호출 제한 시간보다 길다
#    (`PAYMENT_PROVIDER_CALL_LEASE_SECONDS`).
# 3. 호출 결과는 `transition()` 으로 적는다.
#
# 칸 이름 바꾸기 1단계(migration 161, ADR-0021 Amendment 2026-10-31): 배포가 겹치는 동안
# 옛 릴리스는 옛 이름 칸(`prepare_*`)만 읽고 쓴다. 그래서 쓰기는 `transition()` 이 두
# 이름에 같은 값을 넣고, 다른 요청이 남긴 값을 보는 판정(아래 `call_*` 조건·시도 횟수
# 올리기)은 옛 칸으로 한다. 2단계는 판정을 새 칸으로 옮기고, 3단계는 옛 칸을 놓는다.

#: 새 이름 → 옛 이름. `transition()` 이 새 이름으로 받은 값을 옛 칸에도 쓴다.
_PREVIOUS_CALL_NAMES = {
    "provider_call_holder": "prepare_claim_token",
    "provider_call_held_until": "prepare_claim_until",
    "provider_call_attempts": "prepare_attempt_count",
    "provider_call_last_error": "prepare_last_error_code",
}


def _with_previous_call_names(values: dict[str, Any]) -> dict[str, Any]:
    return values | {
        old: values[new] for new, old in _PREVIOUS_CALL_NAMES.items() if new in values
    }


def call_lease_free(now: datetime) -> ColumnElement[bool]:
    """아무도 외부 호출 임대를 잡고 있지 않다(없거나 끝났다)."""
    return or_(Payment.prepare_claim_until.is_(None), Payment.prepare_claim_until <= now)


def call_lease_held_by(token: UUID) -> ColumnElement[bool]:
    """외부 호출 임대가 아직 `token` 의 것이다."""
    return Payment.prepare_claim_token == token


def call_attempted() -> ColumnElement[bool]:
    """외부 호출 임대를 한 번이라도 잡았다."""
    return Payment.prepare_attempt_count > 0


async def find_keyed_order(
    db: AsyncSession, *, member_id: int, idempotency_key: str
) -> Payment | None:
    return await db.scalar(
        select(Payment)
        .where(
            Payment.party_id == member_id,
            Payment.idempotency_key == idempotency_key,
        )
        .execution_options(populate_existing=True)
    )


async def create_keyed_order(
    db: AsyncSession, *, member_id: int, idempotency_key: str, **order: Any
) -> Payment:
    """멱등 키의 주문을 만들고 커밋한다. 이미 있으면(동시에 먼저 만든 쪽 포함) 그 주문이다.

    `order` 는 `create_order` 인자다. 있던 주문이 같은 요청인지는 호출자가 대조한다.
    """
    existing = await find_keyed_order(
        db, member_id=member_id, idempotency_key=idempotency_key
    )
    if existing is not None:
        return existing
    try:
        payment = await create_order(
            db, member_id=member_id, idempotency_key=idempotency_key, **order
        )
        await db.commit()
        return payment
    except IntegrityError:
        # 같은 회원의 동일 요청이 동시에 들어온 경우 unique 제약의 승자를 재사용한다.
        await db.rollback()
        winner = await find_keyed_order(
            db, member_id=member_id, idempotency_key=idempotency_key
        )
        if winner is None:
            raise
        return winner


async def claim_call_lease(
    db: AsyncSession, *, order_no: str, status: str, now: datetime
) -> Payment | None:
    """`status` 인 주문의 외부 호출 임대를 잡는다. 커밋하지 않는다.

    잡으면 시도 횟수(`provider_call_attempts`)를 하나 올린 행을, 다른 요청이 임대 중이거나
    상태가 바뀌었으면 `None` 을 낸다. 호출자는 외부 호출 전에 커밋해 트랜잭션을 닫는다.
    """
    return await transition(
        db,
        order_no=order_no,
        to=status,
        from_statuses=(status,),
        where=(call_lease_free(now),),
        provider_call_holder=uuid4(),
        provider_call_held_until=now
        + timedelta(seconds=get_settings().payment_provider_call_lease_seconds),
        # 옛 릴리스가 올린 횟수도 세도록 옛 칸에서 센다(1단계).
        provider_call_attempts=Payment.prepare_attempt_count + 1,
    )


async def finish_call_lease(
    db: AsyncSession,
    *,
    order_no: str,
    token: UUID,
    from_status: str,
    to: str,
    **values: Any,
) -> Payment | None:
    """임대가 아직 자기 것일 때만 호출 결과를 적고 임대를 푼다. 커밋하지 않는다.

    임대를 잃었으면(제한 시간을 넘겨 다른 요청·worker 가 잡았거나 상태가 바뀜) `None` 이다.
    """
    return await transition(
        db,
        order_no=order_no,
        to=to,
        from_statuses=(from_status,),
        where=(call_lease_held_by(token),),
        provider_call_holder=None,
        provider_call_held_until=None,
        **values,
    )
