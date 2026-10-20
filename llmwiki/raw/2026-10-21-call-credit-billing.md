---
schema_version: "llmwiki-1.0"
id: "RAW-CALL-CREDIT-BILLING-20261021-001"
type: "raw"
title: "Call Credit Billing, Signup Bonus, and Girlfriend-only Special Actions"
description: "Product directive to charge credits for stage calls and girlfriend call minutes, grant a signup bonus, and gate special actions on girlfriend stage"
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
verification: "corroborated"
created_at: "2026-10-21"
updated_at: "2026-10-21"
ingested_into:
  - "../domains/credit-commerce.md"
---
# Call Credit Billing, Signup Bonus, and Girlfriend-only Special Actions

이 문서는 2026-10-21 대표 지시와 서버·클라이언트 공통 계약의 원문 근거다.

## Raw Input

대표 지시:

1. 스테이지 도전(새 통화 시작)마다 30 크레딧 차감.
2. 회원가입하면 200 크레딧 지급.
3. 여자친구 모드 통화는 1분에 30 크레딧 차감.
4. 여자친구 통화 중 크레딧이 떨어지면 입력·응답을 전부 막고 충전 유도.
5. 스테이지 단계(여자친구 전)에서는 특별행동을 전부 잠근다.
6. 여자친구가 되면 애교·상호작용·매력 탭은 무료로 전부 열린다.
7. private 탭은 여자친구여도 전부 유료, 한 편 10 크레딧(한 번 사면 계속 소장).

추가 지시(MY 탭 출석, 37 에 함께 출시): 하루 1회 출석 → 무상 크레딧, 7일 보상 [10,10,20,20,30,30,50],
연속이 끊기면 1일차, 7일을 채우면 다음 날 1일차, 만료 없음, 푸시 없음, 하루 경계 KST 0시, 게스트 불가.
`GET/POST /api/v1/members/me/attendance`, 키 `attendance:{YYYY-MM-DD}`, 403 `ATTENDANCE_DISABLED`·`GUEST_NOT_ALLOWED`.

추가 지시: iOS 에서 빼던 private 특별행동을 서버 스위치(`ios.private_actions_enabled`, 기본 false)로 켤 수 있게 한다.

계약(웹·iOS·Android 세 클라이언트가 동시에 맞춘다): 가격은 공개 `app_config`(`price.call_credit_cost`,
`price.call_retry_cost`, `price.girlfriend_call_per_minute`, `promo.signup_bonus_credits`,
`price.private_action_cost`)이고 서버 기본값은 0(꺼짐). 여자친구 통화는 `video_chatting.billed_until`·
`billed_minutes` 로 1분씩 앞으로 산다. 새 경로 `POST /api/v1/calls/{call_id}/tick`. 잔액 부족은 어디서나
`402 INSUFFICIENT_CREDIT {message, required, available}`.

## Agent Notes

- 2026-10-05 migration 115 는 "서버가 통화에 크레딧을 받지 않는다"는 이유로 통화 가격 행을 넣지 않았다. 이 지시가 그 결정을 뒤집는다 — 147 이 행을 넣는다.
- 특별행동의 웹 무료 규칙(private 가 아닌 유료를 0 크레딧 소장 행으로 열기)은 이 지시로 쓰이지 않게 됐다.
- 반영: [Credit Commerce Domain](../domains/credit-commerce.md).

## Required Follow-up

- 합성 완료.
