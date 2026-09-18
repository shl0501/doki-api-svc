---
schema_version: "llmwiki-1.0"
id: "RAW-CREDIT-COMMERCE-20260918-001"
type: "raw"
title: "Credit commerce, entitlements, and expiring free credit"
description: "Capture the requested product purchase design, server-owned entitlement, idempotent deduction, and free-credit expiry and refund rules"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "llmwiki"
  - "raw"
  - "credit"
  - "commerce"
related_docs:
  - "../decisions/ADR-0022-credit-commerce.md"
  - "../domains/credit-commerce.md"
verification: "corroborated"
created_at: "2026-09-18"
updated_at: "2026-09-18"
ingested_into:
  - "../decisions/ADR-0022-credit-commerce.md"
  - "../domains/credit-commerce.md"
---
# Credit commerce, entitlements, and expiring free credit

## Raw Input

콘텐츠 옆 숫자를 곧바로 차감하지 않고 별도 상품을 두며, 프론트는 상품 id와 화면에
보였던 가격·버전만 보낸다. 주문/구매 id와 최종 가격은 서버가 정한다. 잔액 조회,
차감, 구매 기록, 회원-콘텐츠 권한 기록은 한 트랜잭션으로 묶는다.

중복 탭·재시도·동시 요청, 가격 변경, 잔액 부족, 구매 뒤 가격 변경, 유료 원본 URL
노출, 환불, 무료 크레딧 만료를 함께 해결한다. 무료 크레딧은 유료보다 먼저, 무료끼리는
만료가 가까운 것부터 쓴다. 환불할 때는 원래 lot으로 되돌리되 이미 만료된 무료 몫은
새 무료 크레딧처럼 되살리지 않는다.

## Agent Notes

migration 082에 상품, 상품-쇼츠 연결, 구매 스냅샷, 쇼츠 권한, lot 이동 감사를 추가했다.
구매 API는 회원 범위 `Idempotency-Key`를 요구하고 예상 가격/버전을 비교한다. paid 쇼츠는
활성 권한이 없으면 원본 URL과 variants를 응답하지 않는다.

## Required Follow-up

- 운영 상품 생성·가격 변경을 위한 backoffice 화면과 API를 연결한다. 그 전까지 배포
  상품은 콘텐츠 seed의 product/product_shorts로 관리한다.
- 환불 서비스는 구현됐지만 고객용 자동 환불 라우트는 제품 정책 확정 전 열지 않는다.
- 무료 크레딧의 발급 사유별 유효기간과 운영 만료 배치 주기를 확정한다.
