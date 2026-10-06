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

from datetime import datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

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
        member_id=member_id,
        credit_package_id=package.id,
        order_no=new_order_no(),
        provider=PROVIDER_PORTONE,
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


async def get_order(db: AsyncSession, order_no: str, *, lock: bool = False) -> Payment | None:
    """주문번호(=paymentId)로 찾는다. `lock=True` 면 행을 잠근다.

    결제 확정과 웹훅이 동시에 같은 주문에 들어오는 일이 실제로 있다. 잠그지 않으면
    둘 다 "아직 PAID 가 아니다"를 보고 크레딧을 두 번 적립한다.
    """
    stmt = select(Payment).where(Payment.order_no == order_no)
    if lock:
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


async def get_member_order(
    db: AsyncSession, *, member_id: int, order_no: str
) -> Payment | None:
    """남의 주문을 조회·취소하지 못하게 소유자까지 함께 건다."""
    return await db.scalar(
        select(Payment).where(Payment.order_no == order_no, Payment.member_id == member_id)
    )
