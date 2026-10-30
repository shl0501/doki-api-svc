"""인앱결제 검증·지급 실패. 라우트가 `status_code`·`code` 를 그대로 응답에 싣는다."""

from __future__ import annotations


class IapError(Exception):
    status_code = 400
    code = "IAP_ERROR"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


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
