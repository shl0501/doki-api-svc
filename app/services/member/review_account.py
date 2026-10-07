"""심사 계정의 결제 내역 채우기 — KG이니시스 심사 담당자 요청(2026-10-07 전화).

심사 담당자가 웹 MY → 결제 내역(`GET /api/v1/members/me/payments`)에서 "충전 → 사용 → 남은
잔액"이 어떻게 보이는지 확인하려는데, 심사 계정은 실제로 결제하지 않으니 내역이 비어 있다.
그래서 심사 계정이 처음 들어올 때 한 번만 내역을 만든다.

- **충전**: 무상(free) 크레딧 300 을 `충전` 유형으로 적립한다. 돈을 받지 않았으므로 유상(paid)
  은 0 이고, 문구는 일반 충전과 같은 모양으로 둔다. `payment` 행을 만들지 않으므로 매출·
  PG 대사·환불 경로 어디에도 잡히지 않는다(매출은 `payment` 표가 정본이고 `credit_history` 를
  합산하는 곳은 없다).
- **사용**: 가장 싼 전체 이용가 상품 두 개를 실제 구매 경로(`purchase_product`)로 산다. 그래서
  내역 문구가 진짜 구매와 같고 숏츠 권한도 진짜로 생긴다. 살 상품이 없으면 같은 원장 함수
  (`spend_credits`)로 예시 사용 내역을 남긴다.

모든 쓰기는 원장 함수로만 한다 — 손으로 행을 넣으면 잔액·lot·내역이 어긋난다.
이미 내역이 하나라도 있으면 아무것도 하지 않는다(다시 로그인해도 한 번만). 실패해도 로그인은
막지 않는다 — SAVEPOINT 안에서 돌리고 실패하면 그 안의 쓰기만 되돌린다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.credit.credit_history import CreditHistory
from app.models.credit.product import Product, ProductShorts
from app.models.shorts.shorts import Shorts

logger = logging.getLogger(__name__)

SEED_CHARGE_CREDITS = 300
SEED_CHARGE_REASON = "크레딧 충전 300개"
SEED_REFERENCE_TYPE = "review_account_seed"
#: 살 상품이 없을 때 남기는 예시 사용 내역의 차감액.
FALLBACK_SPEND_CREDITS = (50, 30)
FALLBACK_SPEND_REASON = "숏츠 구매"
USAGE_ENTRIES = 2


async def _cheapest_all_rated_products(
    db: AsyncSession, *, limit: int, now: datetime
) -> list[Product]:
    """판매 중이고, 묶인 쇼츠·캐릭터가 모두 전체 이용가인 상품을 싼 순서로."""
    adult_or_inactive = (
        select(ProductShorts.id)
        .join(Shorts, Shorts.id == ProductShorts.shorts_id)
        .join(Character, Character.id == Shorts.character_id)
        .where(
            ProductShorts.product_id == Product.id,
            (Shorts.audience_rating != "ALL")
            | (Character.audience_rating != "ALL")
            | Shorts.is_active.is_(False)
            | Character.is_active.is_(False),
        )
    )
    has_shorts = select(ProductShorts.id).where(ProductShorts.product_id == Product.id)
    return list(
        await db.scalars(
            select(Product)
            .where(
                Product.is_active.is_(True),
                (Product.available_from.is_(None)) | (Product.available_from <= now),
                (Product.available_to.is_(None)) | (Product.available_to > now),
                exists(has_shorts),
                ~exists(adult_or_inactive),
            )
            .order_by(Product.credit_price, Product.id)
            .limit(limit)
        )
    )


async def ensure_review_credit_history(db: AsyncSession, member_id: int) -> bool:
    """심사 계정에 충전 1건·사용 2건의 내역을 한 번만 만든다. 만들었으면 True.

    커밋은 부른 쪽(`review_login`)이 한다.
    """
    # 원장 모듈은 부를 때 읽는다 — 로그인 라우트를 처음 import 할 때 결제 쪽 모듈 그래프까지
    # 끌고 들어가 순환 import 를 만들지 않도록(2026-10-07 배포 실패 참고).
    from app.services.credit.commerce import CommerceError, purchase_product
    from app.services.credit.ledger import (
        TX_CHARGE,
        InsufficientCredit,
        grant_credits,
        spend_credits,
    )

    # 예시 충전 행이 이미 있으면 다시 넣지 않는다. 다른 내역(가입 보너스 등)이 먼저 있어도
    # 예시는 채운다 — 심사 담당자가 볼 충전·사용 흐름이 빠지면 안 된다.
    already = await db.scalar(
        select(CreditHistory.id)
        .where(
            CreditHistory.member_id == member_id,
            CreditHistory.reference_type == SEED_REFERENCE_TYPE,
        )
        .limit(1)
    )
    if already is not None:
        return False

    now = datetime.now(timezone.utc)
    try:
        async with db.begin_nested():
            await grant_credits(
                db,
                member_id=member_id,
                paid=0,
                bonus=SEED_CHARGE_CREDITS,
                transaction_type=TX_CHARGE,
                reason=SEED_CHARGE_REASON,
                reference_type=SEED_REFERENCE_TYPE,
                idempotency_key=f"review-seed-charge-{member_id}",
                now=now,
            )

            # 값만 꺼내 둔다 — 아래 SAVEPOINT 가 되돌려지면 ORM 객체가 만료될 수 있다.
            candidates = [
                (product.id, product.credit_price, product.price_version)
                for product in await _cheapest_all_rated_products(
                    db, limit=USAGE_ENTRIES, now=now
                )
            ]
            used = 0
            for index, (product_id, price, price_version) in enumerate(candidates, start=1):
                try:
                    async with db.begin_nested():
                        result = await purchase_product(
                            db,
                            member_id=member_id,
                            product_id=product_id,
                            idempotency_key=f"review-seed-buy-{member_id}-{index}",
                            expected_credit_price=price,
                            expected_price_version=price_version,
                            now=now,
                        )
                except (CommerceError, InsufficientCredit) as exc:
                    logger.info(
                        "review seed | product %s skipped: %s", product_id, exc
                    )
                    continue
                # 해외 접속자 무료면 차감 없이 열리기만 한다 — 내역이 생기지 않았다.
                if result.purchase is not None:
                    used += 1

            for index, amount in enumerate(
                FALLBACK_SPEND_CREDITS[used:USAGE_ENTRIES], start=used + 1
            ):
                await spend_credits(
                    db,
                    member_id=member_id,
                    amount=amount,
                    reason=FALLBACK_SPEND_REASON,
                    reference_type=SEED_REFERENCE_TYPE,
                    idempotency_key=f"review-seed-spend-{member_id}-{index}",
                    now=now,
                )
    except Exception:
        # 동시에 두 번 로그인해 같은 idempotency_key 가 부딪힌 경우 등. 로그인은 계속한다.
        logger.exception("review seed | credit history for member %s not created", member_id)
        return False
    logger.info("review seed | credit history created for member %s", member_id)
    return True
