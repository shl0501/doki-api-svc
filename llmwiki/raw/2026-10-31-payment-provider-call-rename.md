---
schema_version: "llmwiki-1.0"
id: "RAW-PAYMENT-PROVIDER-CALL-RENAME-20261031-001"
type: "raw"
title: "Renaming the payment provider-call lease columns in four releases"
description: "User decision on 2026-10-31: rename payment.prepare_claim_token, prepare_claim_until, prepare_attempt_count, prepare_last_error_code and PAYMENT_PREPARE_LEASE_SECONDS to provider_call_* names, in four releases because API deploys run migrations first and then replace tasks one by one, so the previous release keeps running on the new schema"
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
created_at: "2026-10-31"
updated_at: "2026-10-31"
ingested_into:
  - "../decisions/ADR-0021-portone-payment-integration.md"
---
# Renaming the payment provider-call lease columns in four releases

## Raw Input

결제사 호출 임대와 시도 기록 칸은 포트원 사전등록에서 처음 써서 `prepare_` 이름을 달았다.
2026-10-29 빌링키 결제 항목부터 PayPal 주문 생성·빌링키 결제도 같은 칸과 같은 함수
(`orders.claim_call_lease`·`finish_call_lease`)를 쓴다. 그 항목은 이름 바꾸기를 「새 칸 추가 →
새 칸만 사용 → 옛 칸 삭제」 세 릴리스로 미뤘다.

사용자가 2026-10-31 에 이름을 정했다.

| 옛 이름 | 새 이름 |
|---|---|
| `prepare_claim_token` | `provider_call_holder` |
| `prepare_claim_until` | `provider_call_held_until` |
| `prepare_attempt_count` | `provider_call_attempts` |
| `prepare_last_error_code` | `provider_call_last_error` |
| `PAYMENT_PREPARE_LEASE_SECONDS` | `PAYMENT_PROVIDER_CALL_LEASE_SECONDS` |

설정 이름은 deployments·infra·provisioning 어디에도 값이 들어가 있지 않고 코드 기본값(120초)만
쓰여서 1단계에서 바로 바꾼다.

## Why Four Releases

API 배포는 새 이미지로 `alembic upgrade head` 를 먼저 돌리고 성공하면 태스크를 차례로 바꾼다
(deployments `README.md`). 교체가 끝날 때까지 옛 릴리스가 새 스키마 위에서 같이 돈다. 세 단계로는
두 군데가 깨진다.

- 「새 칸만 사용」 릴리스가 새 칸에만 임대를 적으면, 교체 중에 남은 앞 릴리스는 옛 칸을 읽어 임대가
  없다고 보고 같은 주문에 결제사 호출을 한 번 더 건다. 빌링키 결제면 이중 청구다.
- 옛 칸을 지우는 마이그레이션이 먼저 돌면, 아직 옛 칸을 모델에 둔 앞 릴리스의 `Payment` 조회가
  모두 실패한다.

사용자가 네 단계를 골랐다. 각 단계는 앞 단계가 prod 까지 배포된 뒤 병합한다.

1. migration 161 이 새 칸을 더하고 옛 값을 복사한다. 코드는 두 칸에 같이 쓰고 옛 칸으로 판정한다.
2. 판정을 새 칸으로 옮기고 계속 두 칸에 쓴다. 1단계 배포 중에 옛 릴리스가 옛 칸에만 쓴 행이 있을 수
   있으므로, 이 릴리스의 마이그레이션이 새 칸을 옛 칸 값으로 한 번 더 맞춘다(그때는 모든 태스크가
   두 칸에 같이 쓴다).
3. 새 칸만 쓰고 모델에서 옛 칸을 뺀다. 마이그레이션 없음.
4. 옛 칸을 지우는 마이그레이션. 코드 변경 없음.

이름만 그대로 두고 주석으로 설명하는 길도 있었지만 사용자가 네 단계로 정했다.

## Steps 2-4 In One Release

1단계(api-svc PR #243)가 dev 에 배포된 뒤 사용자가 같은 날 다시 정했다. prod 는 보지 않고,
dev 에 1단계가 올라갔으면 남은 단계는 한 번에 올린다.

- migration 162 가 새 칸을 옛 칸 값으로 한 번 더 맞추고(위 2단계의 이유) 옛 칸을 지운다.
- 같은 릴리스의 코드는 새 칸만 읽고 쓴다.
- 이 릴리스의 배포 중에는 남은 1단계 태스크의 `Payment` 조회가 실패한다(옛 칸이 먼저 지워진다).
  dev 의 그 몇 분은 받아들인다.
- prod 는 1단계를 건너뛰고 이 릴리스로 바로 간다. 배포 중 옛 태스크가 실패하는 것은 같다.
