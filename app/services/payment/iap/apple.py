"""App Store 서명 데이터(JWS) 검증 — StoreKit 2 거래와 App Store Server Notifications V2.

애플 공식 `app-store-server-library` 의 `SignedDataVerifier` 로 **오프라인** 검증한다.
x5c 체인을 애플 루트 인증서(Apple Root CA - G3, 같은 폴더의 `AppleRootCA-G3.cer`,
SHA-256 63:34:3A:BF:…:91:79)까지 따라 올라가고, 번들 id·환경·(운영이면) 앱 Apple ID 를
맞춘다. API 키도 네트워크도 필요 없다. OCSP(온라인 폐기 확인)는 끈다 — 요청 경로에서
외부 호출을 하지 않기 위해서다.

## 샌드박스 거래를 운영에서 받는 이유

App Review 심사관은 **운영 빌드에서 샌드박스 계정으로** 결제한다. 운영 서버가 샌드박스
거래를 거절하면 심사에서 "구매가 안 된다"로 반려된다(애플 권고: 운영 검증 실패 시 샌드박스로
재시도). 그래서 `APPLE_IAP_ENVIRONMENT=Production` 이면 운영 → 샌드박스 순으로 검증하고,
어느 환경이었는지를 `payment.store_environment` 에 남긴다. 샌드박스 결제는 돈이 들지 않으므로
정산에서는 이 값으로 거른다. `Sandbox` 서버는 샌드박스만 받는다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

import jwt
from appstoreserverlibrary.models.Environment import Environment
from appstoreserverlibrary.signed_data_verifier import (
    SignedDataVerifier,
    VerificationException,
)

from app.services.payment.iap.catalog import PLATFORM_IOS
from app.services.payment.iap.errors import IapInvalidPurchase
from app.services.payment.iap.grant import PROVIDER_APPLE, StorePurchase

logger = logging.getLogger(__name__)

APPLE_ROOT_CA_G3 = Path(__file__).with_name("AppleRootCA-G3.cer")

#: 회수 대상 알림. REFUND = 환불 승인, REVOKE = 가족 공유 철회 등으로 권한이 사라짐.
REVOKING_NOTIFICATION_TYPES = frozenset({"REFUND", "REVOKE"})
CONSUMABLE = "Consumable"


def account_token_for(member_id: int) -> UUID:
    """결제 회원을 Apple 서명에 묶는 안정적인 UUID. 인증 수단으로 쓰지 않는다."""
    return uuid5(NAMESPACE_URL, f"https://dokilabs.com/apple-iap/member/{member_id}")



@dataclass(frozen=True)
class AppleTransaction:
    purchase: StorePurchase
    bundle_id: str
    transaction_type: str | None
    revoked: bool


@dataclass(frozen=True)
class AppleNotification:
    notification_type: str
    subtype: str | None
    environment: str
    transaction: AppleTransaction | None
    #: 애플이 알림마다 주는 식별자. 재전송도 같은 값이다(「처리 못 한 알림」 행의 키).
    notification_uuid: str = ""


def _unverified_claims(token: str) -> dict[str, Any]:
    """검증을 **통과한 뒤** 원문 클레임을 기록용으로 꺼낸다."""
    return jwt.decode(token, options={"verify_signature": False})


class AppleVerifier:
    def __init__(
        self,
        *,
        bundle_id: str,
        environment: str,
        app_apple_id: int | None,
        root_certificates: list[bytes] | None = None,
    ) -> None:
        roots = root_certificates or [APPLE_ROOT_CA_G3.read_bytes()]
        self._verifiers: list[tuple[str, SignedDataVerifier]] = []
        if environment == "Production":
            self._verifiers.append(
                (
                    "Production",
                    SignedDataVerifier(
                        roots, False, Environment.PRODUCTION, bundle_id, app_apple_id
                    ),
                )
            )
        self._verifiers.append(
            ("Sandbox", SignedDataVerifier(roots, False, Environment.SANDBOX, bundle_id, app_apple_id))
        )

    def _first(self, method: str, token: str):
        """설정된 환경들로 차례로 검증한다. 하나라도 통과하면 (환경, 결과).

        서명 체인 검증은 환경과 무관하게 같고, 각 검증기가 번들 id·환경을 따로 본다.
        그래서 운영 검증기가 샌드박스 데이터를 `INVALID_ENVIRONMENT`(거래) 또는
        `INVALID_APP_IDENTIFIER`(샌드박스 알림엔 앱 Apple ID 가 없다)로 거절해도 다음
        검증기에서 받아 준다. 서명이 틀리면 어느 검증기도 통과시키지 않는다.
        """
        failures: list[str] = []
        for name, verifier in self._verifiers:
            try:
                return name, getattr(verifier, method)(token)
            except VerificationException as exc:
                failures.append(f"{name}:{exc.status.name}")
        logger.warning("apple %s verification failed: %s", method, ", ".join(failures))
        raise IapInvalidPurchase("애플 결제 정보를 확인하지 못했습니다.")

    def _transaction(self, env_name: str, decoded, token: str) -> AppleTransaction:
        if not decoded.transactionId or not decoded.productId:
            raise IapInvalidPurchase("애플 거래에 거래 번호나 상품이 없습니다.")
        price = decoded.price
        amount = (Decimal(price) / Decimal(1000)) if price is not None else None
        purchase = StorePurchase(
            provider=PROVIDER_APPLE,
            platform=PLATFORM_IOS,
            transaction_key=str(decoded.transactionId),
            product_id=str(decoded.productId),
            environment=decoded.rawEnvironment or env_name,
            order_id=decoded.originalTransactionId,
            currency=decoded.currency,
            amount=amount,
            quantity=int(decoded.quantity or 1),
            raw=_unverified_claims(token),
        )
        return AppleTransaction(
            purchase=purchase,
            bundle_id=str(decoded.bundleId or ""),
            transaction_type=decoded.rawType,
            revoked=decoded.revocationDate is not None,
        )

    def verify_transaction(self, signed_transaction: str) -> AppleTransaction:
        env_name, decoded = self._first(
            "verify_and_decode_signed_transaction", signed_transaction
        )
        return self._transaction(env_name, decoded, signed_transaction)

    def verify_notification(self, signed_payload: str) -> AppleNotification:
        env_name, decoded = self._first("verify_and_decode_notification", signed_payload)
        transaction = None
        data = decoded.data
        if data is not None and data.signedTransactionInfo:
            transaction = self.verify_transaction(data.signedTransactionInfo)
        return AppleNotification(
            notification_type=str(decoded.rawNotificationType or ""),
            subtype=decoded.rawSubtype,
            environment=env_name,
            transaction=transaction,
            notification_uuid=str(getattr(decoded, "notificationUUID", None) or ""),
        )
