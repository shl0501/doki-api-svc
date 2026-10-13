---
schema_version: "llmwiki-1.0"
id: "RAW-PAYMENT-CONFIRM-RACE-20261013-001"
type: "raw"
title: "Payment confirmation race between webhook and complete"
description: "dev incident on 2026-10-13 where a webhook-first confirmation made the client complete path auto-cancel a paid order while credits stayed granted; decision to move the PAID transition to a conditional UPDATE, a single confirm entry point, idempotent grants, and outbox-driven compensating cancel"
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
created_at: "2026-10-13"
updated_at: "2026-10-13"
ingested_into:
  - "../decisions/ADR-0021-portone-payment-integration.md"
---
# Payment confirmation race between webhook and complete

## Raw Input

2026-10-13 19:18 KST, dev 에서 PortOne 테스트 채널로 1,000원 결제. 로그 순서:

1. `19:18:43.927` 웹훅(`Transaction.Paid`)이 행을 잠그고 PAID·크레딧 110 적립·commit.
2. `19:18:44.261` `/complete` 가 적립 시도 → `uq_credit_history_member_idempotency`
   위반(`payment:29:grant` 이미 있음) → 예외 → 포트원 전액 취소 호출 → 500.
3. `19:18:44.308` 웹훅(`Transaction.Cancelled`) → "우리 기록에는 취소가 없다" ERROR.

원인: `complete_payment` 가 조회 HTTP 앞에서 읽은 `Payment` 객체가 commit 뒤에도
세션에 남아(`expire_on_commit=False`), 잠금 뒤 `get_order(lock=True)` 가 같은 객체를
속성 갱신 없이 돌려줘 PAID 가드가 READY 를 봤다. 2026-09-18 `3e66f06` 가 "조회 동안
잠금을 잡지 않는다"로 commit → 재잠금 구조를 들여오며 생겼다. dev 웹훅은 그동안 실연동
채널 거래에 테스트 모드 시크릿을 들고 있어 서명이 안 맞았고, 그래서 경주 상대가 없었다.

## Decision

- `PAID` 전이는 조건부 UPDATE(`orders.transition`)로. 이기면 적립, 지면 아무것도 안 함.
- 확정 진입점은 `confirm_paid` 하나. `/complete`·웹훅·빌링·PayPal 이 공유.
- `grant_credits` 는 같은 멱등 키면 기존 내역 반환.
- 보상 취소는 `CANCEL_REQUESTED` + outbox `payment.compensating-cancel`, worker 가 PG 호출.

## Residue

dev member 39 는 결제 29 의 크레딧 110 이 남아 있고 포트원 쪽은 취소된 건이다.
테스트 모드라 돈은 없다. 사람이 정리한다.
