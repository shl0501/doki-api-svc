"""크레딧 상품 구매와 영구 콘텐츠 권한.

외부 결제 호출은 없다. 한 DB transaction 안에서 잔액 잠금, lot 차감, 구매 스냅샷,
권한 부여가 모두 성공하거나 모두 롤백된다. 라우트만 commit한다.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import DomainError
from app.models.character.character import Character
from app.models.credit.product import (
    PURCHASE_COMPLETED,
    PURCHASE_REFUNDED,
    MemberProductPurchase,
    MemberShortsEntitlement,
    Product,
    ProductShorts,
)
from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_lot import CreditLot
from app.models.credit.credit_lot_movement import CreditLotMovement
from app.models.credit.user_credit import UserCredit
from app.models.shorts.shorts import Shorts
from app.services.pricing import viewer_pays_nothing
from app.services.credit.ledger import (
    LOT_FREE,
    TX_REFUND,
    InsufficientCredit,
    _sync_total,
    spend_credits,
)


class CommerceError(DomainError, ValueError):
    """`PRODUCT_NOT_FOUND` 은 404, 나머지 코드는 409. 본문은 `{code, message, **context}`."""

    def __init__(self, code: str, message: str, **context: object) -> None:
        self.code = code
        self.status_code = 404 if code == "PRODUCT_NOT_FOUND" else 409
        self.context = context
        super().__init__(message, extra=context)


class ProductInsufficientCredit(InsufficientCredit):
    """상품 구매의 잔액 부족. 402 이고 옛 detail 은 `{code, required, available}` 이다
    (다른 402 와 달리 `message` 가 없다). 앱이 맨 위 `code` 로 옮기면 `InsufficientCredit`
    하나로 합친다."""

    @property
    def detail(self) -> dict[str, object]:
        return {"code": self.code, "required": self.required, "available": self.available}


@dataclass(frozen=True)
class PurchaseResult:
    #: 해외 접속자 무료(`services.pricing`)로 연 경우 None 이다 — 구매 기록을 남기지 않는다.
    purchase: MemberProductPurchase | None
    wallet: UserCredit
    shorts_ids: tuple[int, ...]
    already_purchased: bool


def _aware(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


#: 등록 스크립트·어드민이 자동으로 붙이는 상품명("쇼츠 #ea661898 (캐릭터 6)"). 사람이 읽을
#: 제목이 아니라서 결제 내역에는 쓰지 않는다.
_GENERATED_SHORTS_NAME = re.compile(r"^쇼츠 #\S+( \(캐릭터 \d+\))?$")
_TITLE_MAX = 40


def _one_line(text: str | None) -> str:
    lines = (text or "").strip().splitlines()
    line = lines[0].strip() if lines else ""
    return line if len(line) <= _TITLE_MAX else line[: _TITLE_MAX - 1].rstrip() + "…"


async def purchase_reason(
    db: AsyncSession, product: Product, shorts_ids: tuple[int, ...]
) -> str:
    """결제 내역(MY → 결제 내역)에 보일 사용 문구.

    "숏츠 구매: <제목> (<캐릭터 이름>)". 제목은 쇼츠 캡션 첫 줄, 없으면 사람이 지은 상품명이다.
    쇼츠 상품이 아니거나 캐릭터 이름을 못 찾으면 예전 문구("상품 구매: <상품명>")로 낸다.
    """
    fallback = f"상품 구매: {product.name}"
    if product.product_type != "shorts" or not shorts_ids:
        return fallback
    row = (
        await db.execute(
            select(Shorts.caption, Character.name)
            .join(Character, Character.id == Shorts.character_id)
            .where(Shorts.id == shorts_ids[0])
        )
    ).first()
    if row is None or not (row[1] or "").strip():
        return fallback
    caption, character_name = row
    title = _one_line(caption)
    if not title and not _GENERATED_SHORTS_NAME.match(product.name or ""):
        title = _one_line(product.name)
    name = character_name.strip()
    reason = f"숏츠 구매: {title} ({name})" if title else f"숏츠 구매 ({name})"
    return reason[:255]


async def purchase_product(
    db: AsyncSession,
    *,
    member_id: int,
    product_id: int,
    idempotency_key: str,
    expected_credit_price: int,
    expected_price_version: int,
    now: datetime | None = None,
) -> PurchaseResult:
    """상품을 사고 연결된 쇼츠 권한을 원자적으로 부여한다."""
    moment = now or datetime.now(timezone.utc)

    # 모든 크레딧 쓰기는 wallet을 첫 잠금으로 삼는다. 구매 두 건과 충전/만료가 같은
    # 회원에게 동시에 와도 이 한 행에서 직렬화되어 lost update와 이중 차감을 막는다.
    from app.services.credit.ledger import _locked_user_credit

    wallet = await _locked_user_credit(db, member_id)
    replay = await db.scalar(
        select(MemberProductPurchase)
        .where(
            MemberProductPurchase.party_id == member_id,
            MemberProductPurchase.idempotency_key == idempotency_key,
        )
        .with_for_update()
    )
    if replay is not None:
        if replay.product_id != product_id:
            raise CommerceError(
                "IDEMPOTENCY_KEY_REUSED",
                "같은 Idempotency-Key를 다른 상품에 사용할 수 없습니다.",
            )
        shorts_ids = tuple(
            await db.scalars(
                select(MemberShortsEntitlement.shorts_id).where(
                    MemberShortsEntitlement.purchase_id == replay.id,
                    MemberShortsEntitlement.revoked_at.is_(None),
                )
            )
        )
        return PurchaseResult(replay, wallet, shorts_ids, True)

    # FOR SHARE: 같은 상품을 사는 서로 다른 회원은 병렬로 진행하되, 가격/버전 변경은
    # 현재 구매 transaction들이 snapshot을 박을 때까지 기다린다.
    product = await db.scalar(
        select(Product).where(Product.id == product_id).with_for_update(read=True)
    )
    if product is None:
        raise CommerceError("PRODUCT_NOT_FOUND", "상품을 찾을 수 없습니다.")
    available_from = _aware(product.available_from)
    available_to = _aware(product.available_to)
    if (
        not product.is_active
        or (available_from is not None and available_from > moment)
        or (available_to is not None and available_to <= moment)
    ):
        raise CommerceError("PRODUCT_NOT_AVAILABLE", "현재 판매하지 않는 상품입니다.")
    if await viewer_pays_nothing(db):
        # 해외 접속자 무료: 차감도 구매·권한 기록도 없이 연결된 쇼츠를 알려 주기만 한다.
        # 열람은 `member_shorts_entitlements` 가 같은 판정으로 연다. 가격 확인도 하지 않는다
        # (화면에는 가격이 0 으로 나간다).
        free_ids = tuple(
            await db.scalars(
                select(ProductShorts.shorts_id)
                .where(ProductShorts.product_id == product.id)
                .order_by(ProductShorts.shorts_id)
            )
        )
        if not free_ids:
            raise CommerceError("PRODUCT_EMPTY", "상품에 연결된 콘텐츠가 없습니다.")
        return PurchaseResult(None, wallet, free_ids, False)
    if (
        product.credit_price != expected_credit_price
        or product.price_version != expected_price_version
    ):
        raise CommerceError(
            "PRICE_CHANGED",
            "상품 가격이 변경되었습니다.",
            credit_price=product.credit_price,
            price_version=product.price_version,
        )

    shorts_ids = tuple(
        await db.scalars(
            select(ProductShorts.shorts_id)
            .where(ProductShorts.product_id == product.id)
            .order_by(ProductShorts.shorts_id)
        )
    )
    if not shorts_ids:
        raise CommerceError("PRODUCT_EMPTY", "상품에 연결된 콘텐츠가 없습니다.")

    entitlement_rows = list(
        await db.scalars(
            select(MemberShortsEntitlement)
            .where(
                MemberShortsEntitlement.party_id == member_id,
                MemberShortsEntitlement.shorts_id.in_(shorts_ids),
            )
            .with_for_update()
        )
    )
    existing_entitlements = {row.shorts_id: row for row in entitlement_rows}
    owned = {row.shorts_id for row in entitlement_rows if row.revoked_at is None}
    if owned:
        code = "ALREADY_OWNED" if len(owned) == len(shorts_ids) else "PARTIALLY_OWNED"
        raise CommerceError(
            code,
            "이미 보유한 콘텐츠가 포함된 상품입니다.",
            owned_shorts_ids=sorted(owned),
        )

    completed = await db.scalar(
        select(MemberProductPurchase.id).where(
            MemberProductPurchase.party_id == member_id,
            MemberProductPurchase.product_id == product.id,
            MemberProductPurchase.status == PURCHASE_COMPLETED,
        )
    )
    if completed is not None:
        # entitlement가 사라졌는데 구매만 남았다면 자동 재결제하지 않는다. 데이터
        # 불일치를 돈을 다시 받는 방식으로 덮으면 안 된다.
        raise CommerceError("PURCHASE_STATE_CONFLICT", "기존 구매 권한을 확인하지 못했습니다.")

    try:
        history, spent_paid, spent_free = await spend_credits(
            db,
            member_id=member_id,
            amount=product.credit_price,
            reason=await purchase_reason(db, product, shorts_ids),
            reference_type="product_purchase",
            idempotency_key=f"purchase:{idempotency_key}",
            now=moment,
        )
    except InsufficientCredit as exc:
        raise ProductInsufficientCredit(
            required=exc.required, available=exc.available
        ) from exc
    purchase = MemberProductPurchase(
        party_id=member_id,
        product_id=product.id,
        credit_history_id=history.id,
        idempotency_key=idempotency_key,
        status=PURCHASE_COMPLETED,
        product_code=product.code,
        product_name=product.name,
        credit_price=product.credit_price,
        price_version=product.price_version,
        spent_paid_credit=spent_paid,
        spent_free_credit=spent_free,
        purchased_at=moment,
    )
    db.add(purchase)
    await db.flush()
    history.reference_id = purchase.id
    for shorts_id in shorts_ids:
        entitlement = existing_entitlements.get(shorts_id)
        if entitlement is None:
            db.add(
                MemberShortsEntitlement(
                    party_id=member_id,
                    shorts_id=shorts_id,
                    purchase_id=purchase.id,
                    granted_at=moment,
                )
            )
        else:
            # UNIQUE(member, shorts) 행은 감사 목적으로 지우지 않는다. 환불 뒤 재구매는
            # revoke된 같은 행을 새 purchase에 연결해 재활성화한다.
            entitlement.purchase_id = purchase.id
            entitlement.granted_at = moment
            entitlement.revoked_at = None
    await db.flush()
    return PurchaseResult(purchase, wallet, shorts_ids, False)


async def member_shorts_entitlements(
    db: AsyncSession, *, member_id: int | None, shorts_ids: list[int]
) -> set[int]:
    """이 사람이 볼 수 있는 유료 쇼츠 id.

    해외 접속자 무료(`services.pricing`)면 산 기록과 상관없이 전부다(비로그인 포함). 이때도
    구매·권한 행은 만들지 않는다 — 스위치를 끄면 다시 잠긴다. 관계 조건(여자친구 단계)은
    부르는 쪽이 따로 본다.
    """
    if not shorts_ids:
        return set()
    if await viewer_pays_nothing(db):
        return set(shorts_ids)
    if member_id is None:
        return set()
    return set(
        await db.scalars(
            select(MemberShortsEntitlement.shorts_id).where(
                MemberShortsEntitlement.party_id == member_id,
                MemberShortsEntitlement.shorts_id.in_(shorts_ids),
                MemberShortsEntitlement.revoked_at.is_(None),
            )
        )
    )


async def primary_shorts_offers(
    db: AsyncSession, shorts_ids: list[int]
) -> dict[int, Product]:
    if not shorts_ids:
        return {}
    rows = await db.execute(
        select(ProductShorts.shorts_id, Product)
        .join(Product, Product.id == ProductShorts.product_id)
        .where(
            ProductShorts.shorts_id.in_(shorts_ids),
            ProductShorts.is_primary_offer.is_(True),
            Product.is_active.is_(True),
        )
    )
    return {shorts_id: product for shorts_id, product in rows.all()}


async def refund_product_purchase(
    db: AsyncSession,
    *,
    member_id: int,
    purchase_id: int,
    reason: str,
    now: datetime | None = None,
) -> tuple[MemberProductPurchase, int]:
    """구매 권한을 회수하고 원래 lot에 환불한다. 커밋은 호출자가 한다.

    크레딧은 원래 만료일을 되살리지 않는다. 환불 시점에 이미 만료된 lot이면(유상·무상
    모두) 그 몫은 복원하지 않아, 환불로 만료 정책을 우회할 수 없게 한다.
    """
    moment = now or datetime.now(timezone.utc)
    from app.services.credit.ledger import _locked_user_credit, _record_expired_lots

    wallet = await _locked_user_credit(db, member_id)
    await _record_expired_lots(
        db, user_credit=wallet, member_id=member_id, now=moment
    )
    purchase = await db.scalar(
        select(MemberProductPurchase)
        .where(
            MemberProductPurchase.id == purchase_id,
            MemberProductPurchase.party_id == member_id,
        )
        .with_for_update()
    )
    if purchase is None:
        raise CommerceError("PURCHASE_NOT_FOUND", "구매 내역을 찾을 수 없습니다.")
    if purchase.status == PURCHASE_REFUNDED:
        return purchase, 0

    rows = (
        await db.execute(
            select(CreditLotMovement, CreditLot)
            .join(CreditLot, CreditLot.id == CreditLotMovement.credit_lot_id)
            .where(
                CreditLotMovement.credit_history_id == purchase.credit_history_id,
                CreditLotMovement.amount_delta < 0,
            )
            .order_by(CreditLotMovement.id)
            .with_for_update()
        )
    ).all()
    restored: list[tuple[CreditLot, int]] = []
    restored_paid = 0
    restored_free = 0
    for movement, lot in rows:
        amount = -int(movement.amount_delta)
        expires_at = _aware(lot.expires_at)
        if expires_at is not None and expires_at <= moment:
            continue
        if lot.remaining_amount + amount > lot.initial_amount:
            raise CommerceError(
                "REFUND_STATE_CONFLICT", "크레딧 lot 환불 상태가 일치하지 않습니다."
            )
        lot.remaining_amount += amount
        restored.append((lot, amount))
        if lot.credit_type == LOT_FREE:
            restored_free += amount
        else:
            restored_paid += amount

    wallet.paid_credit += restored_paid
    wallet.free_credit += restored_free
    _sync_total(wallet)
    history = CreditHistory(
        party_id=member_id,
        user_credit_id=wallet.id,
        transaction_type=TX_REFUND,
        change_amount=restored_paid + restored_free,
        paid_amount=restored_paid,
        free_amount=restored_free,
        paid_balance_after=wallet.paid_credit,
        free_balance_after=wallet.free_credit,
        reason=reason,
        reference_type="product_purchase_refund",
        reference_id=purchase.id,
        idempotency_key=f"refund-purchase:{purchase.id}",
    )
    db.add(history)
    purchase.status = PURCHASE_REFUNDED
    purchase.refunded_at = moment
    entitlements = list(
        await db.scalars(
            select(MemberShortsEntitlement)
            .where(
                MemberShortsEntitlement.purchase_id == purchase.id,
                MemberShortsEntitlement.revoked_at.is_(None),
            )
            .with_for_update()
        )
    )
    for entitlement in entitlements:
        entitlement.revoked_at = moment
    await db.flush()
    for lot, amount in restored:
        db.add(
            CreditLotMovement(
                credit_history_id=history.id,
                credit_lot_id=lot.id,
                amount_delta=amount,
            )
        )
    await db.flush()
    return purchase, restored_paid + restored_free
