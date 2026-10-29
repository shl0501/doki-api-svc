---
schema_version: "llmwiki-1.0"
id: "RAW-STAGE-CHALLENGE-NO-REFUND-20261029-001"
type: "raw"
title: "Stage Challenge Credit Is Not Refunded"
description: "User decision that the stage challenge credit is the price of starting the stage, so a call that got no answer is not refunded"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "llmwiki"
  - "raw"
  - "credit"
  - "call"
related_docs:
  - "../domains/credit-commerce.md"
  - "2026-10-21-call-credit-billing.md"
verification: "corroborated"
created_at: "2026-10-29"
updated_at: "2026-10-29"
ingested_into:
  - "../domains/credit-commerce.md"
---
# Stage Challenge Credit Is Not Refunded

이 문서는 2026-10-29 사용자 결정의 원문 근거다.

## Raw Input

사용자: 스테이지 도전 비용이 30 이지 통화 시작 비용이 30 인 게 아니다. 통화를 시작했을 때 스테이지는 시작된 것이고, 통화 연결은 그 뒤의 일이다.

결정: 도전 값(`price.call_credit_cost`, 키 `call:{id}:start`)은 돌려주지 않는다. 그 판에서 답을 받았는지(연결)와 상관없다.

## Agent Notes

- 2026-10-27 `aedeb43` 이 넣은 「답을 한 번도 받지 못하고 끝난 판의 도전 값을 다음 통화 시작에서 돌려준다」(`call_billing.refund_unplayed_calls`)를 걷어 낸다. 그 규칙에는 사용자 지시 원문이 없었다.
- 걷어 내며 함께 없어지는 위험: 환불이 다음 시작과 한 트랜잭션이라 402 면 환불도 롤백되던 것, 다음 통화를 열지 않는 회원은 돌려받지 못하던 것, 이어하기 때 지갑을 통화보다 먼저 잠그던 순서(api-svc 구조 점검 F06 ①·④).
- 이미 나간 환불(원장 `call:{id}:start:refund`)은 그대로 둔다.
- 반영: [Credit Commerce Domain](../domains/credit-commerce.md) 「Call Credit」 절.
