"""정기결제 — 빌링키 등록·삭제와 저장된 빌링키로 거는 결제.

## 서버가 카드번호를 더는 만지지 않는다

나이스페이 때는 클라이언트가 카드번호·유효기간·비밀번호·생년월일을 **우리 서버로**
보냈고, 서버가 그것을 암호화해 나이스페이에 넘겨 빌키를 받았다. 짧은 순간이지만
평문 카드정보가 우리 프로세스 메모리와 요청 본문을 지나갔다.

포트원 V2 는 클라이언트 SDK(`requestIssueBillingKey`)가 **포트원에 직접** 카드를
넘기고 빌링키만 돌려받는다. 클라이언트는 우리에게 그 빌링키 문자열만 준다. 그래서
이 파일에는 카드번호를 받는 인자가 없고, 앞으로도 두지 않는다.

    나이스페이   앱 → 우리 서버(평문 카드) → 나이스페이 → bid
    포트원       앱 → 포트원(평문 카드) → billingKey → 우리 서버

## 그 빌링키가 정말 우리 것인가

클라이언트가 아무 문자열이나 "내 빌링키"라고 보낼 수 있다. 그래서 저장하기 전에
`GET /billing-keys/{billingKey}` 로 조회한다. 우리 상점의 빌링키가 아니면 포트원이
404 를 주고, 그 응답에서 카드 표시값(발급사·마스킹 번호)도 함께 가져온다.

조회할 때 **항상 member_id 를 함께 건다** — 남의 빌링키 id 를 찍어 보내 남의 카드로
결제하는 길을 막는다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models.credit.billing_key import (
    BILLING_KEY_ACTIVE,
    BILLING_KEY_EXPIRED,
    BillingKey,
)
from app.models.credit.payment import (
    PAYMENT_APPROVING,
    PAYMENT_FAILED,
    Payment,
)
from app.services.credit.offers import is_package_on_sale
from app.services.payment.complete import result_values, settle_from_portone
from app.services.payment.credit_expiry import read_purchase_expiry
from app.services.payment.orders import (
    CURRENCY_KRW,
    call_attempted,
    call_lease_free,
    claim_call_lease,
    create_keyed_order,
    find_keyed_order,
    finish_call_lease,
    get_order,
    get_package,
)
from app.services.payment.errors import (
    CreditPackageNotFound,
    OfferNotAvailable,
    PaymentResultUnknown,
    ReasonedError,
)
from app.services.payment.portone.client import PortOneClient
from app.services.payment.portone.errors import (
    PortOneApiError,
    PortOneError,
    PortOneTransportError,
)

logger = logging.getLogger(__name__)


class BillingKeyNotFound(ReasonedError, PortOneError):
    """그 회원의 살아 있는 빌링키가 아니다. 404, 옛 detail 은 문장. 원인은 `reason`."""

    status_code = 404
    code = "BILLING_KEY_NOT_FOUND"
    default_message = "등록된 결제수단이 아닙니다."


class BillingKeyRefused(BillingKeyNotFound):
    """등록할 수 없는 빌링키다 — 우리 상점 것이 아니거나, 이미 삭제됐거나, 남의 것이다.

    어느 쪽인지 알려 주지 않는다(남의 카드가 등록돼 있다는 사실도 정보다). 400.
    """

    status_code = 400
    code = "BILLING_KEY_REFUSED"
    default_message = "등록할 수 없는 결제수단입니다."


async def list_billing_keys(db: AsyncSession, member_id: int) -> list[BillingKey]:
    return list(
        await db.scalars(
            select(BillingKey)
            .where(
                BillingKey.member_id == member_id,
                BillingKey.status == BILLING_KEY_ACTIVE,
            )
            .order_by(BillingKey.id.desc())
        )
    )


async def get_billing_key(
    db: AsyncSession, *, member_id: int, billing_key_id: int
) -> BillingKey:
    row = await db.scalar(
        select(BillingKey).where(
            BillingKey.id == billing_key_id,
            BillingKey.member_id == member_id,
            BillingKey.status == BILLING_KEY_ACTIVE,
        )
    )
    if row is None:
        raise BillingKeyNotFound(f"billing key {billing_key_id} not found for member")
    return row


def _card_display(payload: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    """빌링키 조회 응답에서 (발급사 코드, 카드 이름, 마스킹 번호)를 꺼낸다.

    포트원은 결제수단을 `methods` 배열로 준다 — 카드 하나만 등록해도 배열이다.
    카드가 아닌 수단(간편결제·계좌)이 섞일 수 있으므로 카드 노드만 찾는다.
    마스킹은 포트원이 해 준 값을 그대로 쓴다. **우리가 번호를 잘라 만들지 않는다.**
    """
    methods = payload.get("methods")
    if not isinstance(methods, list):
        return None, None, None
    for method in methods:
        if not isinstance(method, dict):
            continue
        card = method.get("card")
        if not isinstance(card, dict):
            continue
        publisher = str(card.get("publisher") or card.get("issuer") or "")[:10] or None
        name = str(card.get("name") or "")[:50] or None
        number = str(card.get("number") or "")[:30] or None
        return publisher, name, number
    return None, None, None


async def register_billing_key(
    db: AsyncSession,
    client: PortOneClient,
    *,
    member_id: int,
    billing_key: str,
) -> BillingKey:
    """클라이언트 SDK 가 발급받아 온 빌링키를 확인하고 저장한다.

    빌링키 행은 `bid` 하나에 하나다(`uq_billing_key_bid`). 그래서 `bid` 로만 찾고,
    찾은 행의 회원·상태로 정한다.

        행 없음                  포트원에 확인하고 넣는다
        이 회원의 살아 있는 행    그 행을 낸다(앱이 끊겨 재시도하는 흔한 경우)
        이 회원이 지웠던 행      포트원에 아직 살아 있으면 같은 행을 되살린다
                                (우리 쪽 삭제는 포트원 삭제가 실패해도 진행한다)
        남의 행                  포트원에 묻지 않고 거절한다

    포트원 조회 동안 같은 키를 다른 요청이 먼저 넣을 수 있다. 넣기는 `bid` 충돌을
    무시하고, 넣은 뒤 `bid` 로 다시 읽은 행을 같은 표로 판정한다.

    거절은 모두 `BillingKeyRefused`(400) 하나다 — 포트원이 모른다고 한 키(4xx)도 같다.
    """
    try:
        return await _register_billing_key(
            db, client, member_id=member_id, billing_key=billing_key
        )
    except (BillingKeyRefused, PortOneApiError) as exc:
        logger.info("billing key registration refused member=%s reason=%s", member_id, exc)
        if isinstance(exc, BillingKeyRefused):
            raise
        raise BillingKeyRefused(str(exc)) from exc


async def _register_billing_key(
    db: AsyncSession,
    client: PortOneClient,
    *,
    member_id: int,
    billing_key: str,
) -> BillingKey:
    existing = await _billing_key_by_bid(db, billing_key)
    if existing is not None:
        if existing.member_id != member_id:
            raise BillingKeyRefused("다른 회원의 빌링키다")
        if existing.status == BILLING_KEY_ACTIVE:
            return existing

    payload = await client.get_billing_key_info(billing_key=billing_key)
    if payload.get("deletedAt"):
        raise BillingKeyRefused("이미 삭제된 빌링키다")
    card_code, card_name, masked = _card_display(payload)

    if existing is not None:
        existing.status = BILLING_KEY_ACTIVE
        existing.expired_at = None
        existing.card_code = card_code
        existing.card_name = card_name
        existing.masked_card_no = masked
    else:
        insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
        await db.execute(
            insert(BillingKey)
            .values(
                member_id=member_id,
                bid=billing_key,
                card_code=card_code,
                card_name=card_name,
                masked_card_no=masked,
                status=BILLING_KEY_ACTIVE,
            )
            .on_conflict_do_nothing(index_elements=["bid"])
        )
    await db.commit()

    row = await _billing_key_by_bid(db, billing_key)
    if row is None or row.member_id != member_id or row.status != BILLING_KEY_ACTIVE:
        raise BillingKeyRefused("등록할 수 없는 빌링키다")
    logger.info("billing key registered member=%s id=%s", member_id, row.id)
    return row


async def _billing_key_by_bid(db: AsyncSession, billing_key: str) -> BillingKey | None:
    return await db.scalar(
        select(BillingKey)
        .where(BillingKey.bid == billing_key)
        .execution_options(populate_existing=True)
    )


async def expire_billing_key(
    db: AsyncSession, client: PortOneClient, *, member_id: int, billing_key_id: int
) -> None:
    """빌링키를 포트원과 우리 쪽에서 함께 없앤다.

    포트원 쪽 삭제가 실패해도 **우리 쪽은 지운다**. 사용자가 "결제수단 삭제"를
    눌렀는데 남아 있는 것보다는, 포트원에 고아 빌링키가 남는 편이 낫다 — 우리가
    빌링키를 버리면 그것으로 결제할 방법이 없다.
    """
    row = await get_billing_key(db, member_id=member_id, billing_key_id=billing_key_id)
    try:
        await client.delete_billing_key(billing_key=row.bid, reason="사용자 삭제 요청")
    except PortOneError:
        logger.exception(
            "portone billing key delete failed — 로컬에서는 지운다 (id=%s)", row.id
        )

    row.status = BILLING_KEY_EXPIRED
    row.expired_at = datetime.now(timezone.utc)
    await db.commit()


class BillingChargeConflict(PortOneError):
    """같은 멱등 키를 다른 결제에 썼거나, 같은 결제를 지금 다른 요청이 처리하고 있다.
    409, 옛 detail 은 문장."""

    status_code = 409
    code = "BILLING_CHARGE_CONFLICT"
    detail_form = "text"


async def charge_with_billing_key(
    db: AsyncSession,
    client: PortOneClient,
    settings: Settings,
    *,
    member_id: int,
    billing_key_id: int,
    credit_package_id: int,
    idempotency_key: str,
    customer_email: str | None = None,
    now: datetime | None = None,
) -> Payment:
    """저장된 빌링키로 패키지를 결제하고 크레딧을 적립한다(`_charge_with_billing_key`).

    결제를 건 뒤 결과를 정하지 못하면 `PaymentResultUnknown`(502)이다. 주문은
    `APPROVING` 으로 남고, 같은 키 재요청이나 worker 가 임대가 끝난 뒤 조회로 정한다.
    포트원 조회가 통신 실패든 4xx 든 그 뜻은 같다.
    """
    try:
        return await _charge_with_billing_key(
            db,
            client,
            settings,
            member_id=member_id,
            billing_key_id=billing_key_id,
            credit_package_id=credit_package_id,
            idempotency_key=idempotency_key,
            customer_email=customer_email,
            now=now,
        )
    except PortOneTransportError as exc:
        raise PaymentResultUnknown(str(exc)) from exc
    except PortOneApiError as exc:
        logger.exception("portone billing charge 결과 조회가 거절됐다 — 주문은 APPROVING 으로 남는다")
        raise PaymentResultUnknown(str(exc)) from exc


async def _charge_with_billing_key(
    db: AsyncSession,
    client: PortOneClient,
    settings: Settings,
    *,
    member_id: int,
    billing_key_id: int,
    credit_package_id: int,
    idempotency_key: str,
    customer_email: str | None = None,
    now: datetime | None = None,
) -> Payment:
    """저장된 빌링키로 패키지를 결제하고 크레딧을 적립한다.

    **이 레포에서 서버 호출이 돈을 움직이는 유일한 경로다.** 그래서 일반 결제에는
    없는 `APPROVING` 단계가 여기에만 있다.

    ## 결제 한 건 = 주문 한 건 = 결제 호출 한 번

    주문은 회원 범위 `idempotency_key` 하나에 하나다. 주문번호가 곧 포트원 `paymentId`
    라서, 요청마다 주문을 새로 만들면 응답을 잃은 앱의 재시도가 포트원에는 다른 결제로
    가 두 번 청구된다. 같은 키로 다시 오면 그 주문으로 모이고, **결제 호출은 그 주문의
    첫 임대에서 한 번만 건다.** 다시 결제하려면 앱이 새 키를 보낸다.

    주문은 `APPROVING` 으로 **먼저 커밋한다.** 결제 호출은 길면 30초이고, 그 사이
    프로세스가 죽으면 카드에서는 돈이 빠졌는데 우리 DB 에는 아무 흔적이 없다.

    ## 결과는 포트원 조회가 정한다

    결제 호출이 200 이 아니어도(4xx·5xx·통신 실패) 실패로 단정하지 않고 조회한다.
    포트원은 이미 결제된 `paymentId` 에 4xx(`ALREADY_PAID`)를, 카드사 거절에 502
    (`PG_PROVIDER`)를 준다 — 응답 코드만 보면 돈이 빠진 결제를 실패로 적거나 거절된
    결제를 영영 `APPROVING` 으로 둔다. 조회가 PAID·FAILED 면 그대로 확정한다
    (`complete.settle_from_portone`, 웹훅·`/complete` 와 같은 입구).

    조회에 기록이 없으면(`PAYMENT_NOT_FOUND`) 호출이 포트원에 닿지 않은 것이다.

    - 포트원이 4xx 로 답했으면 그 자리에서 `FAILED`.
    - 통신이 끊겼으면 아직 처리 중일 수 있어 `APPROVING` 으로 두고, 임대가 끝난 뒤
      같은 키 재요청이나 worker 가 다시 조회한다. 그때도 기록이 없으면 `FAILED` 다.
    """
    now = now or datetime.now(timezone.utc)
    payment = await find_keyed_order(
        db, member_id=member_id, idempotency_key=idempotency_key
    )
    if payment is None:
        payment = await _open_charge(
            db,
            member_id=member_id,
            billing_key_id=billing_key_id,
            credit_package_id=credit_package_id,
            idempotency_key=idempotency_key,
        )
    if payment.billing_key_id is None:
        raise BillingChargeConflict("이미 다른 결제에 쓴 요청 키입니다. 새로 요청해 주세요.")
    if (
        payment.credit_package_id != credit_package_id
        or payment.billing_key_id != billing_key_id
    ):
        raise BillingChargeConflict("같은 요청 키를 다른 결제에 사용할 수 없습니다.")
    if payment.status != PAYMENT_APPROVING:
        return payment  # 이미 결론이 난 결제다. 처음 결과를 그대로 낸다.

    claimed = await claim_call_lease(
        db, order_no=payment.order_no or "", status=PAYMENT_APPROVING, now=now
    )
    # 외부 호출 동안 트랜잭션·행 잠금을 잡지 않도록 여기서 끊는다.
    await db.commit()
    if claimed is None or claimed.provider_call_holder is None:
        current = await get_order(db, payment.order_no or "", fresh=True)
        await db.commit()
        if current is not None and current.status != PAYMENT_APPROVING:
            return current
        raise BillingChargeConflict("결제를 처리하고 있습니다. 잠시 뒤 다시 확인해 주세요.")
    if claimed.provider_call_attempts > 1:
        # 앞선 호출의 결과를 모른 채 임대가 끝났다. 다시 걸지 않고 조회로 정한다.
        return await settle_charge(
            db,
            client,
            settings,
            order_no=claimed.order_no or "",
            token=claimed.provider_call_holder,
            unreached={},
        )
    return await _pay(
        db,
        client,
        settings,
        payment=claimed,
        token=claimed.provider_call_holder,
        customer_email=customer_email,
    )


async def _open_charge(
    db: AsyncSession,
    *,
    member_id: int,
    billing_key_id: int,
    credit_package_id: int,
    idempotency_key: str,
) -> Payment:
    """처음 보는 키의 주문을 연다. 판매·만료 설정·카드 확인은 새 결제를 열 때만 한다.

    이미 있는 주문의 재요청은 이 확인을 거치지 않는다 — 결제 뒤 판매가 멈췄거나
    카드를 지웠어도 그 결제의 결과는 받아야 한다.
    """
    package = await get_package(db, credit_package_id)
    if package is None:
        raise CreditPackageNotFound()
    if not await is_package_on_sale(db, package):
        raise OfferNotAvailable()
    # 적립할 만료 설정을 못 읽으면 카드를 긁기 전에 거절한다(`CreditGrantUnavailable`).
    await read_purchase_expiry(db)
    key = await get_billing_key(db, member_id=member_id, billing_key_id=billing_key_id)
    return await create_keyed_order(
        db,
        member_id=member_id,
        idempotency_key=idempotency_key,
        package=package,
        billing_key_id=key.id,
        status=PAYMENT_APPROVING,
    )


async def _pay(
    db: AsyncSession,
    client: PortOneClient,
    settings: Settings,
    *,
    payment: Payment,
    token: UUID,
    customer_email: str | None,
) -> Payment:
    """주문의 첫 임대에서 결제를 한 번 걸고, 결과를 조회로 정한다."""
    order_no = payment.order_no or ""
    key = await db.get(BillingKey, payment.billing_key_id)
    await db.commit()
    if key is None:
        # 주문을 연 뒤 카드 행이 지워졌다. 결제를 걸지 않았으니 실패로 닫는다.
        await _close_unreached(db, order_no=order_no, token=token, values={})
        raise BillingKeyNotFound(f"billing key {payment.billing_key_id} is gone")
    try:
        payload = await client.pay_with_billing_key(
            payment_id=order_no,
            billing_key=key.bid,
            order_name=payment.goods_name or "크레딧",
            amount=int(payment.amount or 0),
            currency=payment.currency or CURRENCY_KRW,
            customer_id=str(payment.party_id),
            customer_email=customer_email,
        )
    except PortOneApiError as exc:
        logger.warning(
            "payment %s 빌링키 결제를 포트원이 거절했다 type=%s — 조회로 정한다",
            order_no,
            exc.error_type,
        )
        return await settle_charge(
            db,
            client,
            settings,
            order_no=order_no,
            token=token,
            unreached={
                "result_code": exc.error_type[:50],
                "result_msg": exc.provider_message[:255],
                **result_values(exc.payload or {}),
            },
        )
    except PortOneTransportError:
        logger.exception("payment %s 빌링키 결제 응답을 받지 못했다 — 조회로 정한다", order_no)
        settled = await settle_charge(db, client, settings, order_no=order_no, token=token)
        if settled.status == PAYMENT_APPROVING:
            raise
        return settled

    logger.info(
        "portone billing-key pay accepted order=%s pgTxId=%s",
        order_no,
        (payload.get("payment") or {}).get("pgTxId")
        if isinstance(payload.get("payment"), dict)
        else None,
    )
    # 빌링키 결제 응답에는 상태도 금액도 없다(`{"payment": {"pgTxId", "paidAt"}}`).
    # 확정에 필요한 값(transactionId·금액·영수증)은 조회로 가져온다.
    return await settle_charge(db, client, settings, order_no=order_no, token=token)


async def settle_charge(
    db: AsyncSession,
    client: PortOneClient,
    settings: Settings,
    *,
    order_no: str,
    token: UUID,
    unreached: dict[str, Any] | None = None,
) -> Payment:
    """빌링키 결제 주문을 포트원 조회로 정한다. 임대(`token`)를 쥔 쪽만 부른다.

    조회가 PAID·FAILED 면 그대로 확정한다. 기록이 없을 때 `unreached` 가 있으면(포트원이
    호출을 거절했거나 앞선 호출의 임대가 끝남) 그 값으로 `FAILED` 를 적고, 없으면
    `APPROVING` 그대로 둔다. 조회가 통신 실패면 예외가 그대로 나가고 주문은 `APPROVING` 이다.
    """
    settlement = await settle_from_portone(db, client, settings, order_id=order_no)
    if settlement.found or unreached is None:
        return settlement.payment
    return await _close_unreached(db, order_no=order_no, token=token, values=unreached)


async def _close_unreached(
    db: AsyncSession, *, order_no: str, token: UUID, values: dict[str, Any]
) -> Payment:
    """포트원에 기록이 없는 주문을 `FAILED` 로 닫는다. 임대가 자기 것일 때만 적는다."""
    closed = await finish_call_lease(
        db,
        order_no=order_no,
        token=token,
        from_status=PAYMENT_APPROVING,
        to=PAYMENT_FAILED,
        **values,
    )
    await db.commit()
    if closed is not None:
        return closed
    current = await get_order(db, order_no, fresh=True)
    await db.commit()
    if current is None:
        raise BillingChargeConflict(f"알 수 없는 주문번호다: {order_no}")
    return current


async def settle_stale_charge(
    db: AsyncSession, client: PortOneClient, settings: Settings, *, now: datetime
) -> bool:
    """결과를 모르는 채 아무도 다시 오지 않은 빌링키 결제 하나를 조회로 정한다(worker).

    worker 는 결제를 걸지 않는다 — 임대를 잡고 조회만 한다. 기록이 없으면 `FAILED` 다.
    임대를 한 번도 잡지 않은 주문은 만든 요청이 곧 잡을 것이라, 임대 길이만큼 지나
    그 요청이 죽은 것이 분명할 때만 본다. 한 건을 다뤘으면 True.
    """
    lease = timedelta(seconds=settings.payment_provider_call_lease_seconds)
    order_no = await db.scalar(
        select(Payment.order_no)
        .where(
            Payment.status == PAYMENT_APPROVING,
            call_lease_free(now),
            or_(call_attempted(), Payment.created_at <= now - lease),
        )
        .order_by(Payment.id)
        .limit(1)
    )
    if order_no is None:
        await db.commit()
        return False
    claimed = await claim_call_lease(db, order_no=order_no, status=PAYMENT_APPROVING, now=now)
    await db.commit()
    if claimed is None or claimed.provider_call_holder is None:
        return True  # 같은 키 재요청이나 다른 worker 가 먼저 잡았다.
    try:
        await settle_charge(
            db,
            client,
            settings,
            order_no=order_no,
            token=claimed.provider_call_holder,
            unreached={},
        )
    except PortOneTransportError:
        # 조회가 닿지 않았다. 임대가 끝나면 다음 바퀴가 다시 묻는다.
        logger.warning("payment %s 빌링키 결제 조회가 닿지 않았다 — 다음 바퀴에 다시 묻는다", order_no)
    return True
