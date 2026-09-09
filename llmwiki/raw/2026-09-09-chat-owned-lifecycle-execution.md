---
schema_version: "llmwiki-1.0"
id: "RAW-CHAT-OWNED-LIFECYCLE-20260909-001"
type: "raw"
title: "Chat-Owned Lifecycle Execution"
description: "Approved internal lifecycle redesign with unchanged public iOS completion semantics"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "conversation"
  - "capacity"
  - "lifecycle"
related_docs:
  - "../decisions/ADR-0017-conversation-progression-ownership.md"
verification: "corroborated"
created_at: "2026-09-09"
updated_at: "2026-09-09"
ingested_into:
  - "../decisions/ADR-0017-conversation-progression-ownership.md"
---
# Chat-Owned Lifecycle Execution

## Raw Input

사용자는 초기 출시 가능한 제품과 동시 통화 1,000명을 목표로 개선을 요청했다. 데이터 유실·중복 처리·재시도 정합성·장애 복구·과부하 제한을 엄격히 검증하고, 완료 작업 객체의 무제한 보존을 해결하도록 지시했다. 작은 RSS 증가만으로 후속 검증을 막지 않으며, 기존 실패 기록과 변경된 판정 근거를 유지해야 한다.

API의 call 소유권과 Chat의 run 소유권을 유지하면서 영속 명령으로 생성·종료를 요청하고, Chat이 평가 준비 상태에 따라 진행한 뒤 API가 완료 결과를 멱등 반영하는 방향을 설명했다. 사용자는 문제별 적용 범위를 확인한 후 “수행해줘.”라고 승인했다. 이력 batch 조회와 준비 대기·실제 stream의 자원 수명 분리도 함께 진행한다.

이번 내부 변경은 공개 iOS의 생성 HTTP 201, 오프닝 SSE, 최종 처리 완료를 의미하는 종료 HTTP 200 계약을 유지한다. 공개 종료 접수와 정산 완료의 응답을 분리하는 제품 변경은 별도 협의 대상이다. 원격 최종 반영 전에는 사용자의 확인을 한 번 받는다.

## Agent Notes

기존 ADR의 API 주도 진행 책임은 명령의 승인과 사업 상태 소유권을 의미한다. Chat이 명시적으로 승인된 명령을 재시작 후 이어서 실행하는 것은 통화 종료 권한을 가져오는 변경이 아니다. Chat은 자연스러운 턴 소진만으로 정산을 승인하지 않는다. 기존 API 정책이 턴 소진을 확인한 뒤 명시적 FINALIZE 명령을 보내는 동작은 유지하며, 명령의 승인 사유를 USER_END로 제한하지 않는다.

정교한 두 단계 가중 스케줄러를 먼저 추가하는 대신, 평가 대기를 DB 상태로 표현하고 실행 슬롯을 반환하는 구조를 구현한다. 별도 worker 배포와 즉시 세션 준비는 이번 구현의 필수 조건으로 추가하지 않는다.

## Required Follow-up

- 구현한 내부 명령·완료 계약, 원문 보존 경계와 재시도 제한을 ADR-0017에 합성한다.
- 실제 PostgreSQL 경합·장애 복구와 동일 예산의 부하 검증 결과를 각각 기록한다.
- 구현 완료, 검증 완료, 미확인 위험을 구분한 뒤 원격 반영안을 검토받는다.
