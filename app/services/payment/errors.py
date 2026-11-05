"""결제 도메인의 업무 예외(포트원·PayPal 공통).

결제사 고유 예외는 `portone/errors.py`·`paypal.py` 에 있다. 여기에는 결제사와 무관한
실패와, 결제사 실패를 「이 유스케이스에서의 뜻」으로 바꾼 예외를 둔다.
"""

from __future__ import annotations


from app.errors import (
    BadRequest,
    Conflict,
    NotFound,
    ReasonedError,
    Unauthorized,
    Unavailable,
    UpstreamFailure,
)




# ── 결제사 실패를 유스케이스의 뜻으로 ─────────────────────────────


class PaymentResultUnknown(ReasonedError, UpstreamFailure):
    """결제를 걸었거나 결제창이 닫힌 뒤 결과를 확인하지 못했다. 주문은 결론 전 상태로 남고
    같은 요청 재시도·웹훅·worker 가 정한다. 502, 옛 detail 은 문장."""

    code = "PAYMENT_RESULT_UNKNOWN"
    default_message = "결제 결과를 확인하지 못했습니다."


class PaymentPrepareFailed(ReasonedError, UpstreamFailure):
    """결제사가 결제 준비(사전등록·주문 생성)를 거절했다. 502, 옛 detail 은 문장."""

    code = "PAYMENT_PREPARE_FAILED"
    default_message = "결제를 준비하지 못했습니다."


class PaymentCancelRejected(BadRequest):
    """결제사가 취소를 거절했다. 400, 옛 detail 은 결제사 문장(없으면 기본 문장)."""

    code = "PAYMENT_CANCEL_REJECTED"
    default_message = "취소에 실패했습니다."


# ── 결제를 열 수 없음(설정·지역·상품) ─────────────────────────────


class PaymentNotReady(Unavailable):
    """결제 시크릿이 없어 결제를 열지 않는다. 503, 옛 detail 은 문장."""

    code = "PAYMENT_NOT_READY"
    default_message = "결제를 준비 중입니다."


class PaymentNotConfigured(Unavailable):
    """결제 채널·redirectUrl 등 배포 설정이 비었다. 503, 옛 detail 은 문장."""

    code = "PAYMENT_NOT_CONFIGURED"
    default_message = "결제가 설정되지 않았습니다."


class BillingNotAvailable(Unavailable):
    """정기결제 계약이 아직이다. 503, 옛 detail 은 문장."""

    code = "BILLING_NOT_AVAILABLE"
    default_message = "정기결제는 아직 준비되지 않았습니다."


class PaymentMethodUnavailable(Unavailable):
    """이 지역에서 쓸 결제수단이 없다. 503 `{code, message}`."""

    code = "PAYMENT_METHOD_UNAVAILABLE"
    detail_form = "object"

    def __init__(self, message: str) -> None:
        super().__init__(message)


class CreditPackageNotFound(NotFound):
    code = "CREDIT_PACKAGE_NOT_FOUND"
    default_message = "크레딧 패키지를 찾을 수 없습니다."


class OfferNotAvailable(Conflict):
    """판매 중이 아닌 상품이다. 409 `{code, message}`."""

    code = "OFFER_NOT_AVAILABLE"
    detail_form = "object"
    default_message = "지금은 구매할 수 없는 상품입니다."

    def __init__(self) -> None:
        super().__init__(self.default_message)


class NotAvailableInRegion(Conflict):
    """이 지역 가격이 없는 상품이다. 409 `{code, message}`."""

    code = "NOT_AVAILABLE_IN_REGION"
    detail_form = "object"
    default_message = "이 지역에서는 구매할 수 없는 상품입니다."

    def __init__(self) -> None:
        super().__init__(self.default_message)


class PackageNotPriced(BadRequest, ValueError):
    """가격이 없는 패키지로 주문을 만들려 했다. 400, 옛 detail 은 문장."""

    code = "PACKAGE_NOT_PRICED"


class InvalidIdempotencyKey(BadRequest):
    code = "INVALID_IDEMPOTENCY_KEY"
    default_message = "Idempotency-Key가 올바르지 않습니다."


# ── 주문·취소 ─────────────────────────────────────────────────────


class PaymentNotFound(NotFound):
    """주문이 없거나 이 회원의 것이 아니다. 404, 옛 detail 은 문장."""

    code = "PAYMENT_NOT_FOUND"
    default_message = "결제 내역을 찾을 수 없습니다."


class RefundViaSupport(Conflict):
    """PayPal 직접 결제의 환불은 운영자가 한다. 409 `{code, message}`."""

    code = "REFUND_VIA_SUPPORT"
    detail_form = "object"
    default_message = "PayPal 결제 취소는 고객센터로 문의해 주세요."

    def __init__(self) -> None:
        super().__init__(self.default_message)


class SelfCancelWindowExpired(Conflict):
    """직접 취소 기간이 지났다. 409 `{code, message, cancel_days}`."""

    code = "SELF_CANCEL_WINDOW_EXPIRED"
    detail_form = "object"

    def __init__(self, cancel_days: int) -> None:
        super().__init__(
            f"결제 후 {cancel_days}일이 지나 직접 취소할 수 없습니다. 고객센터로 문의해 주세요.",
            extra={"cancel_days": cancel_days},
        )


class CreditsAlreadyUsed(Conflict):
    """적립된 크레딧을 일부 써서 자동 취소할 수 없다. 409, 옛 detail 은 문장."""

    code = "CREDITS_ALREADY_USED"
    default_message = "이미 사용한 크레딧이 있어 자동 취소할 수 없습니다. 고객센터로 문의해 주세요."


class AdminTokenRequired(Unauthorized):
    """관리자 토큰이 없거나 맞지 않는다. 401, 옛 detail 은 문장."""

    code = "ADMIN_TOKEN_REQUIRED"
    default_message = "관리자 토큰이 필요합니다."


# ── 포트원 웹훅: 다시 받아도 결과가 같은 실패(「처리 못 한 알림」으로 남긴다) ──────────


class WebhookPaymentIdMissing(BadRequest):
    """결제 완료 통지에 paymentId 가 없다."""

    code = "WEBHOOK_PAYMENT_ID_MISSING"
    default_message = "결제 완료 통지에 paymentId 가 없습니다."


class WebhookOrderUnknown(NotFound):
    """통지가 가리키는 주문이 우리에게 없다."""

    code = "WEBHOOK_ORDER_UNKNOWN"
    default_message = "통지가 가리키는 주문이 없습니다."


class WebhookStatusMismatch(Conflict):
    """통지는 결제 완료인데 조회한 결제는 완료가 아니다(뒤이어 취소된 건일 수 있다)."""

    code = "WEBHOOK_STATUS_MISMATCH"
    default_message = "결제 조회 상태가 완료가 아닙니다."


class WebhookAmountMismatch(Conflict):
    """조회한 결제 금액·통화가 우리 주문과 다르다."""

    code = "WEBHOOK_AMOUNT_MISMATCH"
    default_message = "결제 금액이 주문과 다릅니다."


class WebhookOrderNotClaimable(Conflict):
    """주문이 확정할 수 없는 상태다(취소·실패 등)."""

    code = "WEBHOOK_ORDER_NOT_CLAIMABLE"
    default_message = "확정할 수 없는 주문 상태입니다."
