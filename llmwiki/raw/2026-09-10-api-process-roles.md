---
schema_version: "llmwiki-1.0"
id: "RAW-API-PROCESS-ROLES-20260910-001"
type: "raw"
title: "API Process Role Separation"
description: "Approved HTTP observer and durable control process ownership"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "johnhuh619"
tags:
  - "concurrency"
related_docs:
  - "../decisions/ADR-0017-conversation-progression-ownership.md"
verification: "corroborated"
created_at: "2026-09-10"
updated_at: "2026-09-10"
ingested_into:
  - "../decisions/ADR-0017-conversation-progression-ownership.md"
---
# API Process Role Separation

## Raw Input

승인된 동시성 재설계 A5는 HTTP replica 수와 durable control poller 수를 분리한다. http/control/combined 역할을 제공하고 combined는 로컬 호환 기본값으로 유지한다. HTTP 역할에도 다른 프로세스가 커밋한 create/end 결과를 기다릴 bounded 관찰자는 필요하다. 기존 전체 실행·연결 예산을 유지하고 이미 접수한 작업의 소비·ACK를 rollback 중에도 지속한다.

## Agent Notes

역할별 worker 시작과 health-only control 경로를 구현하고 외부 DB 커밋 관찰, HTTP replica 1/2/4개에서 동일한 소비자 수, shutdown 수명을 검증했다. 역할 설정 자체는 분산 semaphore가 아니며 fleet 총량 검증과 실제 부하 시험은 별도 범위다. ADR-0017과 API Capacity에 이 경계를 합성했다.

## Required Follow-up

- A6 시작 시 fleet 예산 검사 및 동일 총량의 실제 부하 검증을 연결한다.
