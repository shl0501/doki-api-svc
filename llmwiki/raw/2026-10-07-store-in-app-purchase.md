---
schema_version: "llmwiki-1.0"
id: "RAW-STORE-IN-APP-PURCHASE-20261007-001"
type: "raw"
title: "App Store and Google Play consumable credit purchase contract"
description: "User request on 2026-10-07 to verify and grant App Store and Google Play consumable credit purchases with a fixed API contract shared with the iOS and Android teams, five store products, and refund revocation"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "payment"
  - "credit"
  - "iap"
related_docs:
  - "../decisions/ADR-0031-store-in-app-purchase.md"
  - "../domains/credit-commerce.md"
verification: "corroborated"
created_at: "2026-10-07"
updated_at: "2026-10-07"
ingested_into:
  - "../decisions/ADR-0031-store-in-app-purchase.md"
  - "../domains/credit-commerce.md"
---
# App Store and Google Play consumable credit purchase contract

이 문서는 2026-10-07 앱 인앱결제 검증·지급을 요청한 원문 근거다.

## Raw Input

- iOS·안드로이드 담당이 이미 구현 중인 API 계약을 지킨다. `POST /api/v1/payments/iap/apple`
  (`signed_transaction`), `POST /api/v1/payments/iap/google`(`product_id`, `purchase_token`), 응답
  `{"status": "granted" | "already_granted", "credits_granted", "balance"}`.
- 스토어 상품 매핑은 `app_config.iap.products`, 판매 스위치는 공개 설정 `payment.iap_enabled`(기본 false).
- `GET /api/v1/credits/packages` 는 앱 요청에 `store_product_id` 를 더한다. iOS 는
  `X-Client-Platform: ios` 를 보낸다. 안드로이드도 같은 헤더를 쓰도록 전달 중이다.
- 애플은 오프라인 서명 검증, 구글은 Play Developer API 조회. 구글 소비는 클라이언트가 성공 응답 뒤에 한다.
- 환불은 App Store Server Notifications V2 와 Play RTDN 으로 회수한다.
- 인앱 크레딧도 유상 크레딧이며 유효기간은 웹과 같다. 결제 전 본인인증은 적용하지 않는다.
- 심사관은 운영 빌드에서 샌드박스로 결제한다 — 운영에서도 샌드박스 거래를 받고 환경을 기록한다.
- iOS 는 `appAccountToken` 을 싣지 않는다. 지급 대상은 로그인 토큰의 회원이고, 같은 거래가 다른
  회원으로 오면 409 로 거절하고 로그를 남긴다.
- 애플은 첫 심사 뒤 상품을 더할 때마다 상품 심사가 필요하므로 다섯 상품을 미리 만든다.

| 크레딧 | KRW | USD | iOS ID | Android ID |
|---|---|---|---|---|
| 110 (기존 package 5) | 1000 | 0.99 | `com.dokilabs.credits.110` | `credits_110` |
| 550 | 5000 | 4.99 | `com.dokilabs.credits.550` | `credits_550` |
| 1200 | 10000 | 9.99 | `com.dokilabs.credits.1200` | `credits_1200` |
| 2500 | 20000 | 19.99 | `com.dokilabs.credits.2500` | `credits_2500` |
| 6500 | 50000 | 49.99 | `com.dokilabs.credits.6500` | `credits_6500` |

새 패키지 넷은 판매 꺼짐 상태로 만들고, 실제 노출은 패키지 판매 여부와 매핑으로 정하라는 지시였다.

## Decisions Made While Implementing

- `credit_package` 에는 활성 칸이 없다. "가격 0 = 내림" 기존 규약을 따라 201~204 를 가격 0 으로 넣었다.
- 유·무상 비율은 기존 110 상품(유상 100 + 무상 10, 1,000원)처럼 1,000원당 유상 100 으로 잡았다
  (550 = 500 + 50, 1200 = 1000 + 200, 2500 = 2000 + 500, 6500 = 5000 + 1500). 운영자 확인이 필요하다.
- 판매 꺼진 패키지라도 매핑에 있으면 이미 결제된 거래는 지급한다. 스토어는 이미 돈을 받았다.
- 헤더가 없는 앱 빌드를 위해 User-Agent(`CFNetwork`·`Darwin` → iOS, `okhttp`·`Dalvik` → 안드로이드)로 한 번 더 가린다.
- `GOOGLE_PLAY_SERVICE_ACCOUNT_JSON` 은 키 파일의 base64 한 줄로 정했다.

## Open Points

- 유·무상 비율과 활성화 가격은 운영자가 확인한다.
- 같은 레포의 해외 결제(PayPal) 작업과 마이그레이션 head·ADR 번호가 겹칠 수 있다.
