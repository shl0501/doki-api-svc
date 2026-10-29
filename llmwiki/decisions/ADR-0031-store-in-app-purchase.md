---
schema_version: "llmwiki-1.0"
id: "ADR-0031"
type: "decision"
title: "Store In-app Purchase of Consumable Credits on the Existing Payment Ledger"
description: "Sell credits inside the iOS and Android apps through App Store and Google Play consumables, verifying Apple JWS offline against the Apple root and Google purchases by Play API lookup, recording them as payment rows keyed by store transaction, and revoking on store refund notifications"
status: "draft"
owners:
  - "TBD"
tags:
  - "decision"
  - "payment"
  - "credit"
  - "security"
applies_to:
  - "app/services/payment/iap"
  - "app/api/routes/payments_iap.py"
  - "app/api/routes/credits.py"
  - "app/models/credit/payment.py"
  - "alembic/versions/120_store_in_app_purchase.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-10-07-store-in-app-purchase.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-09-apple-iap-readiness.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-29-iap-single-entry.md"
related_docs:
  - "ADR-0021-portone-payment-integration.md"
  - "ADR-0022-credit-commerce.md"
  - "ADR-0026-app-settings-store.md"
  - "../domains/credit-commerce.md"
verification: "corroborated"
created_at: "2026-10-07"
updated_at: "2026-10-29"
review_after: "2027-04-07"
---
# Context

앱 스토어 정책상 앱 안에서 파는 디지털 재화는 스토어 결제로만 팔 수 있다. 웹은 포트원(ADR-0021)으로
크레딧을 팔고 있고, 앱(iOS·안드로이드)에서도 같은 크레딧을 스토어 소모성 상품으로 판다.

# Problem

1. 스토어가 결제했다는 사실을 무엇으로 확인할 것인가.
2. 스토어 결제를 어느 표에 남길 것인가 — 결제 내역·회수·정산이 이미 `payment` 를 본다.
3. 같은 거래가 여러 번 오고(앱 재전송), 환불은 스토어에서 일어난다. 멱등과 회수를 어떻게 할 것인가.
4. App Review 심사관은 운영 빌드에서 **샌드박스**로 결제한다.

# Decision Constraints

- 클라이언트가 보낸 금액·크레딧 수는 믿지 않는다(ADR-0021 원칙 유지).
- 테스트는 외부 호출 없이 돌아야 한다.
- 같은 레포에서 해외 결제(PayPal) 작업이 동시에 돈다 — 기존 결제 파일을 최소한으로 고친다.

# Decision

**애플은 오프라인 서명 검증, 구글은 서버 조회로 판정한다.**

- 애플: StoreKit 2 `Transaction.jwsRepresentation` 을 공식 `app-store-server-library` 의
  `SignedDataVerifier` 로 검증한다. 신뢰점은 레포에 넣은 Apple Root CA - G3 이고 OCSP 는 끈다.
  번들 id·환경·(운영) 앱 Apple ID 를 라이브러리가 맞춘다. 소모성(`Consumable`)만, 환불된 거래는 거절.
- 구글: Play Developer API `purchases.products.get` 을 서비스 계정으로 불러 `purchaseState=0` 만
  지급한다. 서버는 소비(consume)·확인(acknowledge)을 하지 않는다 — 앱이 성공 응답 뒤에 소비한다.

**`payment` 표를 넓힌다.** provider `apple`·`google_play`, `provider_payment_id` 에 애플
`transactionId` 또는 구글 구매 토큰의 SHA-256, 새 칸 `store_product_id`·`store_environment`·
`store_order_id`. 멱등은 기존 `(provider, provider_payment_id)` 유일 제약이 맡는다. `order_no` 는
비워 두어 포트원 라우트(완료·취소·관리자 취소·웹훅)가 스토어 거래에 닿지 않게 한다.

**지급은 기존 원장 경로다.** `grant_credits(reference_type="payment")`로 유상·무상 lot을 나눈다.
Apple 구매 패키지에 포함된 유상·보너스 크레딧은 App Review 3.1.1에 따라 만료되지 않는다.
Android는 기존 `credit.paid_expire_months`·`credit.bonus_expire_days`를 따른다.
같은 거래의 재요청은 `already_granted`, 다른 회원의 재요청은 409 `PURCHASE_ALREADY_USED`다.

**지급 입구 규칙은 두 스토어가 같고 `app/services/payment/iap/purchase.py` 하나에 있다.**
순서는 정회원 → 스토어 확인 → 구매 회원 일치 → 이미 지급한 거래 → 판매 스위치 → 지급이다.

- 정회원만 지급받는다. 게스트·탈퇴 회원은 403 `IAP_MEMBER_REQUIRED`다.
  `GET /payments/iap/apple/status`도 같은 확인을 거쳐 `enabled`, `configured`, `app_account_token`을 반환한다.
- 스토어가 기록한 구매 회원이 로그인 회원과 다르면 409 `PURCHASE_ACCOUNT_MISMATCH`다. 새 iOS 앱은
  status 의 UUID를 Apple 구매의 `appAccountToken`에 싣는다. AND 는 `sha256("doki-member:{id}")`(소문자 hex)를
  `obfuscatedAccountId`에 싣고, Play 조회 응답의 `obfuscatedExternalAccountId`로 돌아온다.
  표시가 없는 거래(옛 빌드)는 통과시킨다. 계정 불일치는 회원에 따른 거절이라 토큰 단위 영구 거절 기억에 넣지 않는다.
- 이미 지급한 거래는 판매 스위치가 내려가도 `already_granted`를 반환해 앱이 거래를 끝낼 수 있다
  (애플 finish, 구글 consume — 구글은 3일 안에 확인되지 않으면 자동 환불한다).

2026-10-09 기존 웹과 동일한 만료 결정이 Apple의 크레딧 만료 금지 규정과 충돌함을 확인했다.
[추가 근거](../raw/2026-10-09-apple-iap-readiness.md)에 따라 Apple 신규 지급의 만료를 제거했다.
기존 지급 행의 만료를 이 코드 변경으로 소급 정정하지는 않는다.

**회수는 스토어 알림으로 한다.** App Store Server Notifications V2(`REFUND`·`REVOKE`)와 Play RTDN
(`voidedPurchaseNotification`)을 받아 `revoke_credits(reference_type="payment_cancel")` 로 되돌린다.
지급 전에 환불이 먼저 오면(애플) 취소된 행을 미리 남겨 이후 지급을 막는다.

**운영 서버도 샌드박스 거래를 받는다.** `APPLE_IAP_ENVIRONMENT=Production` 이면 운영 → 샌드박스
순으로 검증하고 환경을 `store_environment` 에 남긴다. 구글 테스트 구매는 `Test` 로 남는다.

**스위치와 매핑은 `app_config` 에 둔다**(ADR-0026). `payment.iap_enabled`(처음 false)가 지급 라우트를
닫고, `iap.products` 가 패키지 id → 스토어 상품 ID 를 정한다. 회수는 스위치와 무관하게 받는다.

# Decision Rationale

- 애플 JWS 는 애플이 서명한 값이라 네트워크 없이 검증할 수 있다. 공식 라이브러리를 쓰면 체인·OID·
  환경 확인을 우리가 다시 짜지 않는다.
- 구글 구매 토큰은 서명 정보가 없어(영수증 서명은 앱 공개키 기반이고 서버에 두기 번거롭다) 조회가
  가장 단순하고 확실하다.
- 새 표를 만들면 결제 내역의 유효기간, 회수, 정산 쿼리를 두 표로 갈라야 한다.
- 결제 전 본인인증은 적용하지 않는다. 스토어 계정·연령 등급이 맡고 앱에는 성인 콘텐츠가 없다.

# Alternatives Considered

- 애플 App Store Server API(`Get Transaction Info`) 조회.
- 인앱결제 전용 표(`store_purchase`).
- 서버가 구글 구매를 소비(consume)까지 처리.

# Why Alternatives Are Not Selected Now

- App Store Server API 는 키 발급·JWT 서명·네트워크가 필요하다. JWS 오프라인 검증으로 같은 확신을 얻는다.
- 전용 표는 원장·내역·정산의 조인을 늘린다. 다른 점이 칸 셋뿐이다.
- 서버가 먼저 소비하면 응답 유실 때 앱이 미완료 구매를 다시 보낼 근거를 잃는다.

# Evidence

- `tests/services/test_apple_iap_verifier.py` — 자체 인증서 체인으로 라이브러리 실제 경로를 검증
  (샌드박스 수용, 위조 루트·변조·다른 번들 거절, 동봉 루트 지문 확인).
- `tests/routes/test_payments_iap_api.py` — 지급·멱등·타 회원 거절·회수·지급 전 환불·스위치·503.
- `tests/services/test_google_play_iap_client.py` — Play API 호출 모양과 오류 구분(HTTP 모킹).
- `tests/migrations/test_store_in_app_purchase_migration.py` — 칸·설정·패키지 추가와 되돌리기.

# Accepted Downsides And Technical Debt

- 구글은 금액·통화를 주지 않아 `payment.amount`·`currency` 가 비어 있다. 정산은 Play 보고서로 한다.
- 이미 쓴 크레딧은 회수되지 않는다(포트원과 같다). 차액은 경고 로그로만 남는다.
- RTDN 은 URL 비밀 토큰으로만 인증한다. Pub/Sub OIDC 인증은 아직 아니다.
- 애플 환불을 놓치면(알림 URL 미등록·장애) 회수되지 않는다. 주기적 대사는 아직 없다.

# Must Preserve

- 금액·크레딧 수를 클라이언트에서 받지 않는다. 크레딧은 `iap.products` → `credit_package` 로 정한다.
- 매핑이 살아 있으면 판매 꺼진(가격 0) 패키지라도 이미 결제된 거래는 지급한다.
- 스토어 거래 행의 `order_no` 는 비워 둔다.
- 회수 라우트는 판매 스위치가 꺼져 있어도 동작한다.
- 지급 입구 규칙(정회원·구매 회원 일치·이미 지급한 거래가 스위치보다 먼저)은 두 스토어가
  `iap/purchase.py` 하나를 지난다. 라우트에 스토어별 규칙을 두지 않는다(2026-10-29 항목).
- 운영 서버는 샌드박스 거래를 지급하되 `store_environment` 를 남긴다.

# Reconsider When

- 구독 상품을 팔게 될 때(갱신·유예·업그레이드 처리가 필요하다).
- 환불 누락이 실제로 생겨 App Store Server API·Voided Purchases API 대사가 필요해질 때.

# Related Code And Documents

- `app/services/payment/iap/` — 애플 검증, 구글 조회, 지급·회수, 상품 매핑.
- `app/services/payment/iap/purchase.py` — 두 스토어의 지급 입구 규칙.
- `app/api/routes/payments_iap.py` — 준비 상태·지급·회수 라우트(예외를 HTTP 로 바꾸기만 한다).
- `alembic/versions/120_store_in_app_purchase.py` — 칸·설정·패키지 201~204.

# Amendments

## 2026-10-29 — 지급 입구 규칙을 두 스토어에 하나로 걸었다

구조 점검(F03 ①②③)에서 구글 지급 라우트가 애플 라우트에 있던 세 장치를 갖지 않은 것을 찾았다.
판매 스위치를 이미 지급했는지보다 먼저 봐서 응답을 잃은 토큰이 스위치를 내린 동안 503 이었고(소비
못 하면 3일 뒤 자동 환불), 구매 회원을 대조하지 않아 다른 회원으로 로그인한 기기의 복구가 남의 구매를
받았으며, 게스트에게 지급했다. 입구 규칙이 스토어마다 라우트에 따로 있어 애플 쪽만 고쳐졌기 때문이다
([원문](../raw/2026-10-29-iap-single-entry.md)).

- 입구 규칙을 `app/services/payment/iap/purchase.py` 로 옮기고 두 스토어가 같은 순서로 지난다.
- 구글의 구매 회원 대조를 더했다(Reconsider When 의 조건이 채워졌다).
- 회귀 테스트 `tests/routes/test_payments_iap_api.py` 끝의 세 건.

