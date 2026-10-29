---
schema_version: "llmwiki-1.0"
id: "RAW-PAYMENT-PREPARE-ENTRY-20261029-001"
type: "raw"
title: "Payment preparation worker overwrote READY orders"
description: "Structure audit finding F01-1 on 2026-10-29: the payment worker pre-registered the same order as the request path and wrote its result without checking the status, so a READY order could fall back to PREPARE_FAILED; decision to keep the request path as the only preparation entry, take a request lease, move every preparation transition to the conditional UPDATE, and leave the worker only expiring stale preparations"
status: "archived"
source_layer: "raw"
event_type: "root_cause"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "llmwiki"
  - "raw"
  - "payment"
related_docs:
  - "../decisions/ADR-0021-portone-payment-integration.md"
verification: "corroborated"
created_at: "2026-10-29"
updated_at: "2026-10-29"
ingested_into:
  - "../decisions/ADR-0021-portone-payment-integration.md"
---
# Payment preparation worker overwrote READY orders

## Raw Input

api-svc 구조 점검 F01(PG 단건결제) ①, 코드 읽기로 확인했고 운영 발생 여부는 보지 않았다.

- 요청 경로는 주문을 만들 때 `prepare_available_at = now` 를 확정한 뒤 사전등록을 불렀다.
  호출 동안(최대 30초) 1초 주기 worker 가 같은 행을 집어 사전등록을 따로 걸 수 있었다.
- worker 의 `finish_prepare` 는 임대 토큰만 대조하고 상태를 보지 않고 대입했다. 요청
  경로가 만든 READY 가 PREPARE_FAILED(두 번째 사전등록이 4xx)나 PREPARING 으로 돌아갔다.
- worker 가 먼저 PREPARE_FAILED 를 쓰면 요청 경로는 READY 로 바꾸지 않은 채 그 행을
  반환했고, 라우트는 상태를 보지 않고 결제창 값을 내줬다.
- PREPARE_FAILED 는 확정 가능한 상태가 아니라, 그 주문으로 결제가 끝나면 확정도 보상도
  일어나지 않는다.
- worker 가 READY 로 만들어도 결제창 값은 요청 응답으로만 사용자에게 가므로, worker 의
  사전등록 재시도는 같은 키 재요청이 하는 일을 미리 하는 것 말고 하는 일이 없었다.

## Decision

사용자 결정(2026-10-29): 최소 수정이 아니라 구조로 푼다. 입구는 요청 경로 하나.

- 결제사 준비 호출(포트원 사전등록·PayPal 주문 생성)은 요청 경로만 건다. 다시 거는 것은
  같은 멱등 키의 재요청이다.
- 요청은 준비 임대(`prepare_claim_token`·`prepare_claim_until`)를 조건부 UPDATE 로 잡은
  뒤에만 호출한다. 임대는 `PAYMENT_PREPARE_LEASE_SECONDS`(기본 120초)이고 호출 제한
  시간보다 길어야 한다. 임대 중인 같은 키 요청은 409.
- 준비 단계 전이(PREPARING → READY·PREPARE_FAILED·EXPIRED, READY → EXPIRED)는 모두
  `orders.transition()` 이고, 결과는 임대 토큰이 자기 것일 때만 적는다.
- `prepare_payment`·`prepare_paypal_payment` 는 READY 가 아닌 주문을 반환하지 않는다.
- worker 는 아무도 다시 부르지 않은 채 기한이 지난 PREPARING 을 EXPIRED 로 닫기만 한다.
- migration 156 이 `prepare_available_at` 과 `ix_payment_prepare_due` 를 지우고 PREPARING
  기한 부분 인덱스 `ix_payment_preparing_expiry` 를 만든다.
