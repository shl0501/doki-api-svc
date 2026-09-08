---
schema_version: "llmwiki-1.0"
id: "RAW-CHAT-STREAM-RECONCILIATION-CAPACITY-20260909-001"
type: "raw"
title: "Durable Chat Stream Reconciliation and Backlog Capacity"
description: "Accepted durable scheduling, per-pair unfinished-reference capacity, trusted upstream error boundary, and measured load-test limits"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "chat"
  - "capacity"
  - "reconciliation"
related_docs:
  - "../decisions/ADR-0017-conversation-progression-ownership.md"
verification: "corroborated"
created_at: "2026-09-09"
updated_at: "2026-09-09"
ingested_into:
  - "../decisions/ADR-0017-conversation-progression-ownership.md"
---
# Raw Input

사용자는 높은 부하에서 미완료 Chat 참조가 앞쪽 누락에 가려지지 않도록 영속적인 예정 시각, claim token, lease와 실패 횟수를 `chat_stream_turn`에 추가하기로 했다. 확인 작업은 한 번에 32개로 제한하고, 404 누락은 1·2·4·8·16·30초 간격으로 미룬다. 명시적인 복구는 backoff를 기다리지 않지만 활성 lease를 침범하지 않는다. 유한 run의 `ABANDONED`나 완료된 FREE_CHAT의 미접수 참조는 원격 닫힘과 새 조회의 누락을 확인한 뒤에만 퇴역한다.

한 sweep의 monotonic 실행 제한은 claim 전에 시작하며, 기본값은 32개의 직렬 REST 입장 대기·원격 조회와 한 DB 트랜잭션 여유를 합친 119초다. 실행 제한이 끝나면 새 HTTP·저장·defer·summary를 시작하지 않고 진행 중인 DB 명령과 세션 정리만 drain한다. claim lease는 실행 119초 + DB 명령 15초 + close·invalidate 정리 16초 + 여유 10초인 160초다. 비엄격 sweep의 timeout은 `unfinished=true`, `next_due` 미상으로 남겨 후속 확인이 실제 due 행과 만료 claim을 다시 찾게 한다. 아직 claim하지 않은 33번째 이후 due 행은 이 lease에 묶지 않는다.

회원·캐릭터별 `pending`·`streaming` 참조는 모든 프로세스가 공유하는 DB 상한 64개를 둔다. 아직 run에 연결되지 않은 행도 계산한다. 같은 ID의 진행 중·완료 재조회는 새 용량을 쓰지 않고, 실패한 턴의 재제출은 다시 미완료가 되므로 용량을 쓴다. 상한을 넘은 새 요청은 스트림을 열기 전에 `503 CHAT_STREAM_CAPACITY_EXCEEDED`, `retryable=true`, `Retry-After: 1`로 거절한다.

Chat의 알려진 오류 envelope는 실제 필드 구조, 허용된 상태·코드 조합, 최대 16 KiB 본문을 검증한다. 공개 경계에는 신뢰된 code·retryable과 유효한 429·503 `Retry-After`만 전달하고 원문 오류 문구는 노출하지 않는다.

# Evidence

065 전의 로컬 합성 시험에서 Chat `ea8a6e5`, API `c918205`는 일반 100명 workload의 180/180턴과 high-100 workload의 800/800턴을 성공했으며 누락과 오류는 0이었다. high-100은 120초 동안 초당 6.667턴을 처리했고 서버 추가 지연 p95는 168.207ms, 전체 응답 p95는 676.830ms였다. 생성 0.5초와 평가 1초의 가짜 제공자를 사용했다.

초당 20턴 과부하 시험은 오류 parser 결함으로 실패했고, 누락된 앞쪽 참조가 뒤쪽 복구를 가리는 starvation을 발견했다. 065와 parser 수정 뒤의 동일한 live workload, 1,000명, 실제 provider 및 iOS는 아직 검증하지 않았다.

# Required Follow-up

migration 065를 애플리케이션보다 먼저 적용하고 기존 미완료 행의 복구 진행과 pair별 적체를 관찰한다. claim을 drain하고 스케줄 컬럼 제거를 허용하는 reader를 준비하기 전에는 downgrade하지 않는다. 실제 provider 할당량과 iOS 재시도는 별도 운영 검증으로 확인한다.
