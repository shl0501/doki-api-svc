---
schema_version: "llmwiki-1.0"
id: "RAW-API-SHARED-CAPACITY-20260908-001"
type: "raw"
title: "API Shared Capacity and Finalization Runner"
description: "Accepted API capacity boundaries and unchanged mobile completion contract"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "capacity"
  - "finalization"
related_docs:
  - "../decisions/ADR-0017-conversation-progression-ownership.md"
verification: "corroborated"
created_at: "2026-09-08"
updated_at: "2026-09-08"
ingested_into:
  - "../decisions/ADR-0017-conversation-progression-ownership.md"
---
# Raw Input

사용자는 용량 개선 항목 1~5의 구현을 승인했다. API에는 프로세스 공유 조회 제한, 이력 압력에서 보호되는 정산 예약분, 유일한 정산 실행 경로, 클립 선택 시 짧은 DB 트랜잭션 및 제공자 호출 제한을 요구했다. HTTP 연결 취소가 수락한 정산 작업을 취소해서는 안 되며, iOS의 기존 POST/SSE 및 완료 시에만 200을 반환하는 계약을 유지한다.

# Agent Notes

REST 풀 20개를 짧은 요청 8개, 이력 조회 8개, 정산 4개로 나눈다. 동시 정산 시도는 기본 2개이며, 이력과 정산의 원본 조회도 각 예약분을 사용한다. 요청별 본문 캐시는 유지하고 프로세스 공유 본문 캐시는 만들지 않는다. 기다리는 요청 수와 대기 시간도 제한한다.

분류와 클립 선택의 실제 제공자 호출은 공유 동시성 제한을 항상 적용한다. 확인되지 않은 운영 RPM·TPM은 만들지 않으며, 강제 적용에는 명시적인 할당량과 출력 토큰 상한이 필요하다. 기본 shadow 모드에서는 요청 파라미터를 바꾸지 않는다. 프롬프트·콘텐츠·모델과 C2의 원본 결과·순서·고정값·FAILED 간격을 변경하지 않는다.

공개 용량 오류는 `503 ASSESSMENT_CAPACITY_EXCEEDED`, `retryable=true`, 1초 이상의 `Retry-After`다. 기존 `ASSESSMENT_BACKLOG`도 계속 인식한다. generation/delivery worker를 다시 만들지 않는다.

# Required Follow-up

운영 제공자 할당량은 배포 시 전체 프로세스 수와 다른 서비스의 할당량을 합산해 검증한다. 실제 배포와 iOS 검증은 통합 작업자가 조정한다. 이 변경은 스키마 마이그레이션을 추가하지 않는다.

# Integration Review Follow-up

통합 검토에서 새 shield/drain 취소 처리가 유한한 DB 호출을 전제로 하지만 기존 엔진에 명시적 pool·connect·statement timeout이 없다는 점을 지적했다. 기존 서버 설정이 제한을 보장한다는 증거도 없으므로 PostgreSQL 제한을 유한하고 설정 가능하게 적용하고, 시도·lease 관계와 경계 테스트를 보완하도록 요청했다. 기존 풀 총량을 불필요하게 늘리지 않고 SQLite 검증도 유지한다.

앱 엔진에 풀 획득 2초, 연결 3초, SQL 5초, 잠금 2초, 클라이언트 명령 6초를 적용한다. 정산의 DB 명령과 세션은 각각 15초, 정리는 close와 invalidate 각각 8초로 제한한다. 기본 풀 크기 5개와 추가 연결 10개를 유지하며, 시도 249.75초와 DB 종료 경계를 반영한 lease 402.75초의 관계를 문서화한다. 실제 운영 DB나 원격 설정은 변경하지 않는다.
