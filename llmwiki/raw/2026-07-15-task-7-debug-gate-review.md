---
schema_version: "llmwiki-1.0"
id: "RAW-TASK7-DEBUG-GATE-20260715-001"
type: "raw"
title: "Task 7 Production Debug Gate Review Constraint"
description: "Review constraint requiring the conversation dev fallback to remain closed when debug is false"
status: "archived"
source_layer: "raw"
event_type: "review_constraint"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "johnhuh619"
tags:
  - "llmwiki"
  - "raw"
  - "auth"
  - "chat"
related_docs:
  - "../domains/auth-domain.md"
  - "../../app/api/deps.py"
  - "../../tests/routes/test_dev_member_fallback.py"
verification: "corroborated"
created_at: "2026-07-15"
updated_at: "2026-07-15"
ingested_into:
  - "../decisions/ADR-0008-character-chat-port.md"
---
# Task 7 Production Debug Gate Review Constraint

이 문서는 Task 7 리뷰에서 확인된 운영 보안 게이트 제약의 raw evidence다.

## Raw Input

- `get_member_id_allow_dev`의 `debug=False` 분기는 토큰 없는 요청을 `401`과 `WWW-Authenticate: Bearer`로 거부해야 한다.
- 운영 설정에서 이 분기가 dev 멤버 `dev@dokilabs.local`을 생성하지 않는지 `POST /api/v1/conversations/vivian/messages` 통합 테스트로 고정해야 한다.
- 테스트는 함수 본문이 직접 호출하는 `app.api.deps.get_settings`를 `monkeypatch`로 교체해야 하며, 운영 `Settings` 검증을 만족하는 비개발용 테스트 설정을 사용해야 한다.

## Agent Notes

`app/api/deps.py`의 구현은 이미 위 계약을 따르고 있었고, 누락된 회귀 테스트를 `tests/routes/test_conversations_send.py`에 추가했다. 이 제약은 dev 폴백이 운영에서 우발적으로 열리지 않도록 유지해야 하는 인증 안전성 조건이다.

## Required Follow-up

- 관련 auth 문서와 Task 7 테스트가 이 제약을 계속 반영하는지 확인한다.
- 합성 필요 여부를 판단한 뒤 필요하면 `llmwiki-synthesize`로 current 문서에 반영한다.
