from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.products import ProductPurchaseRequest, ProductPurchaseResponse
from app.db.session import get_db
from app.services.credit.commerce import CommerceError, purchase_product
from app.services.credit.ledger import InsufficientCredit
from app.services.content_access import ContentAccessDenied, require_product_access
from app.api.content_access import access_denied


router = APIRouter(prefix="/api/v1", tags=["products"])


@router.post(
    "/products/{product_id}/purchase",
    response_model=ProductPurchaseResponse,
    status_code=status.HTTP_200_OK,
)
async def purchase(
    product_id: int,
    payload: ProductPurchaseRequest,
    idempotency_key: str = Header(
        alias="Idempotency-Key", min_length=8, max_length=64
    ),
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    try:
        await require_product_access(
            db, product_id=product_id, member_id=member_id
        )
    except ContentAccessDenied as exc:
        raise access_denied(exc) from exc
    try:
        result = await purchase_product(
            db,
            member_id=member_id,
            product_id=product_id,
            idempotency_key=idempotency_key,
            expected_credit_price=payload.expected_credit_price,
            expected_price_version=payload.expected_price_version,
        )
        await db.commit()
    except InsufficientCredit as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={
                "code": "INSUFFICIENT_CREDIT",
                "required": exc.required,
                "available": exc.available,
            },
        ) from exc
    except CommerceError as exc:
        await db.rollback()
        status_code = (
            status.HTTP_404_NOT_FOUND
            if exc.code == "PRODUCT_NOT_FOUND"
            else status.HTTP_409_CONFLICT
        )
        raise HTTPException(
            status_code=status_code,
            detail={"code": exc.code, "message": exc.message, **exc.context},
        ) from exc

    purchase = result.purchase
    wallet = result.wallet
    if purchase is None:
        # 해외 접속자 무료(`services.pricing`): 차감·구매 기록 없이 연다.
        return ProductPurchaseResponse(
            purchase_id=0,  # 0 = 기록 없는 무료(앱이 null 을 디코딩하지 못한다)
            product_id=product_id,
            status="free",
            credit_price=0,
            spent_paid_credit=0,
            spent_free_credit=0,
            balance=wallet.total_credit,
            paid_credit=wallet.paid_credit,
            free_credit=wallet.free_credit,
            unlocked_shorts_ids=list(result.shorts_ids),
            already_purchased=False,
        )
    return ProductPurchaseResponse(
        purchase_id=purchase.id,
        product_id=purchase.product_id,
        status=purchase.status,
        credit_price=purchase.credit_price,
        spent_paid_credit=purchase.spent_paid_credit,
        spent_free_credit=purchase.spent_free_credit,
        balance=wallet.total_credit,
        paid_credit=wallet.paid_credit,
        free_credit=wallet.free_credit,
        unlocked_shorts_ids=list(result.shorts_ids),
        already_purchased=result.already_purchased,
    )
