---
schema_version: "llmwiki-1.0"
id: "RAW-IAP-SINGLE-ENTRY-20261029-001"
type: "raw"
title: "Google Play grants skipped the entry rules Apple already had"
description: "Structure audit findings F03-1, F03-2 and F03-3 on 2026-10-29: the Google grant route checked the sales switch before an existing grant, never compared the signed member, and granted guests, because the entry rules lived per store in the route and only Apple's were fixed; decision to move both stores through one service entry"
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
  - "../decisions/ADR-0031-store-in-app-purchase.md"
verification: "corroborated"
created_at: "2026-10-29"
updated_at: "2026-10-29"
ingested_into:
  - "../decisions/ADR-0031-store-in-app-purchase.md"
  - "../domains/credit-commerce.md"
---
# Google Play grants skipped the entry rules Apple already had

## Raw Input

api-svc 구조 점검 F03(앱 인앱결제) ①②③. 코드 읽기로 찾았고, 회귀 테스트로 재현했다.

- ① 구글 라우트가 판매 스위치(`ensure_enabled`)를 이미 지급했는지(`existing_grant`)보다 먼저
  봤다. 스위치를 내린 동안 「지급했는데 응답을 잃은」 토큰도 503 이고, AND 는 실패면 소비하지
  않는다. 3일 안에 확인되지 않은 구매는 구글이 자동 환불한다.
- ② 구글 라우트는 구매 회원을 대조하지 않았다. AND 는 `obfuscatedAccountId` 에
  `sha256("doki-member:{id}")` 를 싣지만 서버는 읽지 않았다. A 가 산 뒤 응답을 잃고 B 로
  로그인하면 복구가 그 구매를 B 에게 보냈다.
- ③ 구글 라우트는 게스트에게 지급했다(애플은 403).
- 세 장치는 2026-10 `b4ce033` 이 애플 라우트에만 넣었다. 입구 규칙이 스토어마다 라우트에
  따로 있어서 한쪽만 고쳐졌다.

## Decision

사용자 결정(2026-10-29): 원인이 하나라 한 번에 구조로 푼다. 구글 계정 표시가 있고 로그인 회원의
해시와 다를 때만 409, 표시가 없으면 통과(애플과 같은 호환 규칙).

- `app/services/payment/iap/purchase.py` 하나가 두 스토어에 같은 순서로 규칙을 건다: 정회원 →
  스토어 확인 → 구매 회원 일치 → 이미 지급한 거래는 스위치와 상관없이 `already_granted` →
  처음 보는 거래만 스위치 확인 → 지급.
- 라우트는 그 함수를 부르고 예외를 HTTP 로 바꾸기만 한다. 구글 조회 앞의 중간 commit 과 외부
  호출도 서비스로 옮겼다.
- 계정 불일치는 회원에 따른 거절이라 토큰 단위 영구 거절 기억(10분)에 넣지 않는다.
