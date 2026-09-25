---
schema_version: "llmwiki-1.0"
id: "RAW-SPECIAL-CLIP-PURCHASE-ACCESS-20260925-001"
type: "raw"
title: "Special clip credit purchase and adult access enforcement"
description: "User approval to turn special-action paid and adult flags into enforced server-owned access across web, iOS, and Android"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "johnhuh619"
tags:
  - "llmwiki"
  - "special-action"
  - "credit"
  - "adult-access"
related_docs:
  - "../decisions/ADR-0014-character-clip-asset-placement.md"
  - "../decisions/ADR-0022-credit-commerce.md"
  - "../domains/content-access.md"
verification: "corroborated"
created_at: "2026-09-25"
updated_at: "2026-09-25"
ingested_into:
  - "../decisions/ADR-0014-character-clip-asset-placement.md"
  - "../decisions/ADR-0022-credit-commerce.md"
  - "../domains/content-access.md"
  - "../domains/credit-commerce.md"
---
# Special clip credit purchase and adult access enforcement

## Raw Input

특별행동 영상의 `paid`·`ADULT` 표시를 실제 API 접근 통제와 크레딧 구매에 연결하고,
웹·iOS·Android에서 잠금·가격·구매 흐름을 구현한다.

## Agent Notes

- 특별행동 한 편의 초기 가격은 10크레딧이며 `app_config.price.call_action_cost`가 정본이다.
- 구매는 영구 해금이다. 회원·클립별 entitlement와 구매 당시 가격·유무료 소비량·원장 연결을 보존한다.
- `ADULT` 영상은 익명·미인증·미성년에게 원본 URL을 주지 않으며, 성인 자격을 먼저 확인한 뒤에만 구매한다.
- 클라이언트는 URL을 가리는 역할만 하지 않는다. 서버가 잠긴 응답에서 URL을 제거한다.
- 자동 통화 클립 API에서도 유료·성인 특별행동을 제외해 우회 전달을 막는다.

## Deferred Policy

- 특별행동 구매 환불·기간제 권한은 이번 범위에 포함하지 않는다.
- iOS·Android의 네이티브 본인인증 화면은 별도 작업이며, 현재 미인증 안내는 웹 본인인증을 가리킨다.
