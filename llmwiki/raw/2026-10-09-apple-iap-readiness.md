---
schema_version: "llmwiki-1.0"
id: "RAW-APPLE-IAP-READINESS-20261009-001"
type: "raw"
title: "Apple purchase readiness and member-bound delivery"
description: "Request to develop iOS credit purchases against the existing backend, adding server readiness and account binding and removing expiration from Apple-purchased credits"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "payment"
  - "iap"
related_docs:
  - "../decisions/ADR-0031-store-in-app-purchase.md"
  - "../domains/credit-commerce.md"
verification: "corroborated"
created_at: "2026-10-09"
updated_at: "2026-10-09"
ingested_into:
  - "../decisions/ADR-0031-store-in-app-purchase.md"
  - "../domains/credit-commerce.md"
---
# Apple purchase readiness and member-bound delivery

## Raw Input

- 사용자는 인앱 결제 개발을 요청하며 백엔드가 이를 지원하는지 확인하도록 했다. 현재 진행 중인 앱 심사는 유지하고 실제 구매·마이크 테스트·소리 변경은 수행하지 않는다.
- 기존 서버에 Apple JWS 검증·멱등 지급·환불 회수가 있다. 공통 판매 스위치만으로 Apple 검증 설정 준비를 알 수 없으므로 구매 전 회원 인증된 상태 API가 필요하다.
- 기존 ADR-0031과 테스트는 Apple 구매분에도 웹의 크레딧 만료 정책을 적용한다. Apple App Review 3.1.1은 인앱으로 구매한 크레딧의 만료를 금지한다. 이 충돌을 발견하고 Apple 구매 패키지 전체에 만료를 적용하지 않도록 수정한다. 웹과 Android 설정은 보존한다.
- 공식 근거: https://developer.apple.com/app-store/review/guidelines/#in-app-purchase

## Agent Notes

- `GET /api/v1/payments/iap/apple/status`는 `enabled`, `configured`, 회원의 `app_account_token`을 반환한다. UUID는 회원 PK에서 안정적으로 파생하며 인증 수단으로 쓰지 않는다.
- 새 iOS 구매는 Apple의 `appAccountToken`을 전달한다. 검증된 서명 안의 토큰이 요청 회원과 다르면 `PURCHASE_ACCOUNT_MISMATCH`로 거절한다. 과거 토큰 없는 거래는 기존 지급·멱등 계약을 보존한다.
- 이미 지급된 거래는 판매 스위치가 내려가도 확인 응답을 받을 수 있어 앱이 미완료 거래를 종료할 수 있다. 신규 지급은 스위치를 따른다.
- 로컬 Xcode 거래는 실제 서버 지급 경로에 전달하지 않는다. 개발 테스트 결과는 실 Apple Sandbox 구매·지급 검증을 대신하지 않는다.

## Required Follow-up

- 서버 변경 배포와 Apple 검증 설정 확인 후 개발 서명 빌드로 Sandbox 구매·지급을 검증한다.
- 첫 인앱 상품은 구매 가능한 새 앱 버전과 함께 심사한다.
- 이 변경은 신규 Apple 지급의 만료를 제거한다. 이전에 지급된 Apple lot이 있다면 별도 데이터 점검과 정정 절차가 필요하다.
