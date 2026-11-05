"""인앱결제 검증·지급 실패와 구독 판매 입구의 거절.

`IapError` 는 응답 `{code, message}`(옛 detail 도 같은 꼴)이고 상태는 하위 클래스가 정한다.
"""

from __future__ import annotations

from app.errors import Conflict, DomainError, Forbidden, NotFound, Unauthorized


class IapError(DomainError):
    """인앱결제 실패의 뿌리. 400 `{code, message}`."""

    status_code = 400
    code = "IAP_ERROR"
    detail_form = "object"

    def __init__(self, message: str) -> None:
        super().__init__(message)


class IapMemberRequired(IapError):
    """정회원이 아니다(게스트·탈퇴). 지급할 계정이 없다."""

    status_code = 403
    code = "IAP_MEMBER_REQUIRED"


class IapNotConfigured(IapError):
    """이 스토어의 키·번들 id 가 서버에 없다."""

    status_code = 503
    code = "IAP_NOT_CONFIGURED"


class IapDisabled(IapError):
    """운영 스위치 `payment.iap_enabled` 가 꺼져 있다."""

    status_code = 503
    code = "IAP_DISABLED"


class IapInvalidPurchase(IapError):
    """서명·번들·환경 검증에 실패했거나 스토어가 모르는 구매다."""

    status_code = 400
    code = "INVALID_PURCHASE"


class IapUnknownProduct(IapError):
    """`iap.products` 에 없는 스토어 상품이다."""

    status_code = 400
    code = "UNKNOWN_PRODUCT"


class IapPurchasePending(IapError):
    """결제가 아직 끝나지 않았다(구글 보류 결제). 끝나면 다시 보낸다."""

    status_code = 409
    code = "PURCHASE_PENDING"
    #: 결제가 끝나면 결과가 달라진다. 콜백은 이 실패를 「처리 못 한 알림」으로 남기지 않고
    #: 409 그대로 돌려 재전송을 받는다.
    retryable = True


class IapPurchaseRevoked(IapError):
    """환불·취소된 구매다. 크레딧을 주지 않는다."""

    status_code = 409
    code = "PURCHASE_REVOKED"


class IapPurchaseOwnedByOther(IapError):
    """같은 거래가 다른 회원에게 이미 지급됐다."""

    status_code = 409
    code = "PURCHASE_ALREADY_USED"


class IapCreditGrantUnavailable(IapError):
    """크레딧 만료 설정을 읽지 못해 적립할 수 없다(`payment.credit_expiry`). 구매는 소비하지 않는다."""

    status_code = 503
    code = "CREDIT_GRANT_UNAVAILABLE"


class IapStoreUnavailable(IapError):
    """스토어 API 와 통신하지 못했다. 잠시 뒤 다시 시도하면 된다."""

    status_code = 502
    code = "STORE_UNAVAILABLE"


class IapPurchaseAccountMismatch(IapError):
    """스토어가 기록한 구매 회원(애플 `appAccountToken`·구글 `obfuscatedExternalAccountId`)과
    지급을 요청한 회원이 다르다."""

    status_code = 409
    code = "PURCHASE_ACCOUNT_MISMATCH"


# ── 구독 판매 입구(`routes/subscriptions.py`). 옛 detail 은 `{code}` 하나다. ──


class SubscriptionsUnavailable(NotFound):
    """구독 판매 입구가 닫혀 있다. 404 `{code}`."""

    code = "SUBSCRIPTIONS_UNAVAILABLE"
    detail_form = "object"


class SubscriptionMemberRequired(Forbidden):
    """활성 회원이 아니다. 403 `{code}`."""

    code = "MEMBER_REQUIRED"
    detail_form = "object"


class SubscriptionNotForSale(Conflict):
    code = "SUBSCRIPTION_NOT_FOR_SALE"
    detail_form = "object"


class SubscriptionTermsRequired(Conflict):
    """게시 중인 구독 약관 문서가 아니다. 409 `{code}`."""

    code = "SUBSCRIPTION_TERMS_REQUIRED"
    detail_form = "object"


class SubscriptionTermsChanged(Conflict):
    """더 새 구독 약관이 있다. 409 `{code}`."""

    code = "SUBSCRIPTION_TERMS_CHANGED"
    detail_form = "object"


class SubscriptionAlreadyActive(Conflict):
    """구독 중이고 상위 플랜으로 바꾸는 것이 아니다. 409 `{code}`."""

    code = "SUBSCRIPTION_ALREADY_ACTIVE"
    detail_form = "object"


class RtdnTokenInvalid(Unauthorized):
    """구글 RTDN 푸시 URL 의 토큰이 맞지 않다. 401, 옛 detail 은 문장."""

    code = "RTDN_TOKEN_INVALID"
    default_message = "토큰이 맞지 않습니다."
