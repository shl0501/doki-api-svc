"""앱 인앱결제(애플 App Store · 구글 Play) 소모성 크레딧 검증·지급·회수 (ADR-0031).

포트원 결제(`app.services.payment`)와 **같은 `payment` 행·같은 원장**을 쓰지만 경로는 따로다.
스토어가 돈을 받고, 우리는 스토어가 서명했거나(애플) 스토어에 물어본(구글) 거래만 믿는다.
"""

from app.services.payment.iap.errors import (
    IapCreditGrantUnavailable,
    IapDisabled,
    IapError,
    IapInvalidPurchase,
    IapMemberRequired,
    IapNotConfigured,
    IapPurchaseOwnedByOther,
    IapPurchasePending,
    IapPurchaseRevoked,
    IapStoreUnavailable,
    IapUnknownProduct,
)
from app.services.payment.iap.grant import (
    ALREADY_GRANTED,
    GRANTED,
    PROVIDER_APPLE,
    PROVIDER_GOOGLE,
    GrantResult,
    StorePurchase,
    grant_store_purchase,
    revoke_store_purchase,
)

__all__ = [
    "ALREADY_GRANTED",
    "GRANTED",
    "PROVIDER_APPLE",
    "PROVIDER_GOOGLE",
    "GrantResult",
    "IapCreditGrantUnavailable",
    "IapDisabled",
    "IapError",
    "IapInvalidPurchase",
    "IapMemberRequired",
    "IapNotConfigured",
    "IapPurchaseOwnedByOther",
    "IapPurchasePending",
    "IapPurchaseRevoked",
    "IapStoreUnavailable",
    "IapUnknownProduct",
    "StorePurchase",
    "grant_store_purchase",
    "revoke_store_purchase",
]
