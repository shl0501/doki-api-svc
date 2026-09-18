---
schema_version: "llmwiki-1.0"
id: "RAW-PAYMENT-OUTBOX-20260918-001"
type: "raw"
title: "Durable payment preparation and receipt email outbox"
description: "Capture the decision to persist PortOne preparation before external I/O and atomically enqueue receipt email after credit grant"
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
  - "payment"
related_docs:
  - "../decisions/ADR-0021-portone-payment-integration.md"
verification: "corroborated"
created_at: "2026-09-18"
updated_at: "2026-09-18"
ingested_into:
  - "../decisions/ADR-0021-portone-payment-integration.md"
---
# Durable payment preparation and receipt email outbox

## Raw Input

클라이언트는 상품 id만 보내고 서버가 주문번호·가격 snapshot을 만든다. 서버는 PortOne
사전등록 뒤 결제창 값을 반환하고, 결제 완료 조회가 확인되면 payment 갱신과 크레딧
지급을 같은 트랜잭션으로 묶는다. 완료 메일은 같은 트랜잭션에서 outbox에 기록하고
worker가 비동기로 발송한 뒤 공급자 성공 응답을 확인해 완료 처리한다.

DB와 PortOne HTTP는 하나의 트랜잭션으로 묶을 수 없으므로 사전등록 전 상태를 먼저
커밋하고 재시도 가능한 상태와 lease를 남긴다. 사용자가 결제하지 않은 사전등록은
청구가 아니며, 기한이 지나면 로컬 주문을 만료시킨다.

## Agent Notes

`PREPARING`·회원별 멱등성 키·30분 기한을 payment에 추가하고, 범용
`outbox_event`를 추가했다. 결제 확정 HTTP는 행 잠금 밖으로 옮겼다. 메일 공급자는
AWS SES v2로 구현했지만 발신 주소가 설정되지 않으면 작업을 소비하지 않는다.

## Required Follow-up

- 운영 PortOne 채널에서 실제 단건 결제와 웹훅을 확인한다.
- SES verified sender와 IAM 권한을 설정하고 실제 메일의 수신·중복 가능성을 확인한다.
