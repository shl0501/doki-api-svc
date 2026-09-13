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
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
  - "../../docs/api-capacity.md"
verification: "corroborated"
created_at: "2026-09-08"
updated_at: "2026-09-09"
ingested_into:
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
  - "../../docs/api-capacity.md"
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

# Observer Rejection Follow-up

1,000명 로컬 합성 시험에서 세션 관찰자 상한 거절이 run 부재로 변환되어 opening에 502를 반환하는 경계를 확인했다. 관찰자 거절을 오류 코드가 있는 재시도 가능한 503으로 보존하고, 기존 상한과 영속 작업의 소유권을 유지하는 수정을 승인했다. 이 수정으로 해당 부하 시험의 실패 판정을 바꾸거나 1,000명 처리 용량을 입증하지 않는다.

세션·pair·종료 관찰자는 상한에 걸렸을 때 제한된 DB 조회로 완료 여부를 다시 확인한다. 아직 기다려야 하는 세션·pair는 `CHAT_STREAM_CAPACITY_EXCEEDED`, 미완료 종료는 기존 `CHAT_SETTLEMENT_UNAVAILABLE`을 사용하며, 모두 HTTP 503과 `retryable=true`, `Retry-After: 1`을 반환한다. 프로세스 SSE 상한도 같은 재시도 메타데이터를 제공한다. 저장된 세션 요청·멱등 키·종료 의도·claim을 버리지 않으며, 뒤늦게 완료된 결과와 반복 종료의 200·단일 이력 반영을 보존한다. `tests/services/test_call_observer_capacity.py`에 실제 관찰자 상한과 DB 상태 전환을 이용한 회귀를 추가했다. 변경된 애플리케이션 revision의 전체 검증과 부하 재검증은 별도로 필요하다.

# First Opening Recovery Follow-up

보존된 시험 DB와 HTTP 기록을 대조하던 중, 첫 opening 응답이 성공한 뒤 메시지를 보냈지만 opening의 유한 결과 반영이 지연되어 인사 이력이 빠진 사례를 확인했다. 기존 생략 조건이 접수 순서 대신 완료된 메시지의 현재 존재 여부만 보았기 때문이다. 먼저 접수된 인사는 후속 메시지보다 늦게 복구돼도 보존하고, 메시지 이후에 접수된 opening만 기존 규칙대로 생략하는 수정을 승인했다.

변하지 않는 API 턴의 `created_at`을 비교하고, 복구 이력에는 정본 `occurredAt`을 유지한다. 재조회 시 참조 중복과 방의 최신 메시지 역행을 막는 기존 처리를 보존한다. `tests/test_opening_stream.py`에 pinned·generated 인사의 지연 복구와 같은 접수 시각 경계를 추가했다. 이는 초기 opening을 실제로 먼저 전달한 사례의 수정이며, 종료 실패 뒤 잘못된 통화 상태로 새 메시지를 보내던 시험 드라이버 문제와 구분한다. 과거 누락 행을 자동으로 보정하거나 실패한 시험을 통과로 바꾸지 않는다.

독립 검토에서 기존 `created_at`의 Python 시각은 API replica 사이에서 순서가 바뀔 수 있음을 확인했다. 새 PostgreSQL admission만 pair 잠금 뒤 INSERT의 `clock_timestamp()`로 기록하고 `RETURNING`으로 읽도록 보완했다. 트랜잭션 시작 시각인 `now()`나 별도 조회를 사용하지 않는다. `tests/integration/test_stream_admission_clock_postgres.py`는 실제 PostgreSQL의 독립 연결에서 서로 반대인 호스트 시계 오차와 먼저 시작했지만 늦게 접수하는 트랜잭션을 함께 구성하여 인사 이력·정본 순서·멱등성·최신 메시지 보존을 확인한다. SQLite의 기존 처리, 다른 시각 필드와 과거 행은 변경하지 않는다.
