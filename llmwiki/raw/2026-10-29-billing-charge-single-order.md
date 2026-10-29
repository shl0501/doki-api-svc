---
schema_version: "llmwiki-1.0"
id: "RAW-BILLING-CHARGE-ORDER-20261029-001"
type: "raw"
title: "Billing-key charge retries could charge twice"
description: "Structure audit finding F02-4 on 2026-10-29: the billing-key charge created a new order and PortOne paymentId per request, recorded every 4xx as FAILED and read PortOne's 502 card decline as a transport failure; decision to bind one Idempotency-Key to one order, call PortOne once on the order's first lease, settle every non-200 by lookup through the same entry as /complete, and let the worker settle abandoned APPROVING orders by lookup only"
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
# Billing-key charge retries could charge twice

## Raw Input

api-svc 구조 점검 F02(빌링키 결제) ④, 코드 읽기와 회귀 테스트로 확인했다. 앱이 이 엔드포인트를
부르는 곳은 아직 없어 운영 피해는 없다.

- `charge_with_billing_key` 는 요청마다 `create_order` 로 새 `order_no` 를 만들고 그 값을 포트원
  `paymentId` 로 썼다. 응답을 못 받은 재시도는 포트원에 다른 결제로 가 두 번 청구된다.
- 결제 호출이 4xx 면 조건 없이 `payment.status = FAILED` 를 대입했다. 포트원은 이미 결제된
  `paymentId` 에 409 `ALREADY_PAID` 를 준다. 그 주문은 `CLAIMABLE_STATUSES` 밖이라 웹훅도 확정하지
  못하고 보상 취소도 걸리지 않는다.
- 포트원 V2 OpenAPI(`developers.portone.io/schema/v2.openapi.json`)에서 빌링키 결제의 카드사 거절은
  502 `PG_PROVIDER` 다. 우리 클라이언트는 5xx 를 `PortOneTransportError` 로 바꾸므로 거절된 결제가
  `APPROVING` 으로 남았다. `APPROVING` 을 정리하는 길은 웹훅뿐이었다.
- 확정 직전의 조회·금액 대조·`confirm_paid` 가 `billing.py` 안에 따로 있었고, 금액 대조는 통화를
  보지 않았다.

## Decision

사용자 결정(2026-10-29). 서브에이전트 여섯(일관성·확장성·정합성 관점마다 독립 설계 하나와 제안
비판 하나)의 평가를 거쳐 정했다.

- `/billing/charge` 는 `Idempotency-Key` 필수. 회원 범위 키 하나에 주문 하나이고 결제창 주문과
  같은 유일 제약을 쓴다. 같은 키 재요청은 처음 결과를 낸다(실패 포함). 다시 결제하려면 새 키다.
- 결제 호출은 외부 호출 임대를 잡은 요청이 주문의 첫 임대에서 한 번만 건다. 같은 `paymentId` 로
  결제를 다시 걸지 않으므로 포트원의 중복 거절에 기대지 않는다.
- 결제 호출이 200 이 아니면 조회로 정한다. 기록이 없을 때 4xx 는 `FAILED`, 통신 실패는
  `APPROVING` 으로 두고 임대가 끝난 뒤 재요청이나 worker 가 다시 조회한다. 그때도 없으면 `FAILED`.
- 조회 결과 적용은 `/complete` 와 같은 `settle_from_portone` 하나다. 멱등 키 주문과 외부 호출
  임대는 `orders.py` 의 공용 함수를 준비·PayPal 과 함께 쓴다.
- 임대 칸 이름(`prepare_claim_*`)을 일반 이름으로 바꾸는 일은 별도 릴리스 단계로 한다.
- 정기결제의 회차 식별은 구독 FK·회차 칸과 회차 단위 유일 제약으로 하고 `idempotency_key` 에
  의미를 담지 않는다.

확인하지 못한 것: 빌링키 결제에도 `Transaction.Paid`·`Transaction.Failed` 웹훅이 오는지(문서는
「예약 결제 포함, 모든 결제 수단」이라고만 적는다), 502 `PG_PROVIDER` 뒤 조회에 FAILED 기록이
반드시 남는지. 설계는 둘 다에 기대지 않는다.
