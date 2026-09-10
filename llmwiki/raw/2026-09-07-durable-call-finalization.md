---
schema_version: "llmwiki-1.0"
id: "RAW-DURABLE-CALL-FINALIZATION-20260907-001"
type: "raw"
title: "Durable Call Finalization Scope"
description: "Accepted scope for API-owned durable settlement with the existing iOS completion contract"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "chat"
  - "finalization"
  - "concurrency"
related_docs:
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
verification: "corroborated"
created_at: "2026-09-07"
updated_at: "2026-09-07"
ingested_into:
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
---
# Raw Input

사용자는 iOS 출시를 기준으로 chat-svc의 내부 상태와 사용자 증가 시 동시성 문제를 점검해 달라고 요청했다. generation-worker는 레거시라고 명시했다. HTTP finalize 요청이 끝까지 살아 있어야만 정산이 완료되는 구조를 개선하되 기존 iOS 흐름이 유지되는지 확인한 뒤, “추천 범위로 선택해야겠다”라고 범위를 선택했다.

# Agent Notes

추천 범위는 api-svc가 영속적인 정산 작업의 유일한 조정 주체가 되고, 기존 chat-svc finalize API를 재시도하는 방식이다. 생성은 inline으로 유지하고 공개 202 응답이나 iOS 통화 재개 기능을 추가하지 않는다. 완료 응답의 의미를 보존하며, 수락한 종료 요청은 HTTP 연결이나 프로세스의 수명과 독립적으로 처리한다.

통화와 run의 내부 연결을 먼저 고정하고, DB 시각·lease token·요청 버전·회원과 캐릭터 단위 잠금으로 중복 처리와 경합을 제어한다. 자동 정산은 사용자 종료 요청 없이 통화를 닫지 않는다. 연결을 확인할 수 없는 과거 통화에는 종료 수락을 기록하지 않으며, FREE_CHAT에 임의의 판정을 만들지 않는다.

# Required Follow-up

두 서비스의 회귀 테스트와 실제 PostgreSQL 동시성 테스트를 수행한다. 배포 전 마이그레이션 순서와 작업자 설정을 확인하고, 실제 iOS에서 종료·오류 후 재시도·결과 화면·다음 단계 진입을 검증한다.
