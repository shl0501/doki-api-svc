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

후속 재시도 신원 고정의 API·Chat 후보 구현과 제한된 회귀는 준비됐고 실부하 검증은 대기 중이다. API가 Chat에 보내는 비공개 message와 opening 요청에 양의 정수 `targetAttempt`를 넣고, Chat은 지정된 attempt만 시작하거나 재생한다. attempt 2의 중복 요청은 attempt 3을 자동으로 시작하지 않는다. 공개 iOS 계약은 바꾸지 않는다.

API는 Chat POST 전에 유한한 preflight를 수행한다. 신규 요청임이 확인되면 attempt 1을 지정하고, 기존 요청은 알려진 접수·terminal 증거로 현재 attempt와 재생·재시도 target을 정한다. 실행 중이거나 접수 여부가 불명확하면 재시도 가능한 응답을 반환하며 POST하지 않는다. 실패한 attempt `N`을 `PENDING`으로 되돌릴 때 pair 상한 64개의 자리를 예약하고 `N+1`을 재시작 뒤에도 같은 target으로 유지한다. 이전 POST가 늦게 도착할 수 있으므로 재시도 `PENDING` 참조를 나이만으로 해제하지 않으며, 정확한 target의 결과 또는 확인된 close/end로만 해소한다. 별도 provider generation worker와 만료 전 admission은 이 범위에 포함하지 않는다.

각 요청은 finite preflight 전에 최대 attempt를 고정한다. 경쟁 요청이 더 새 실패를 반영해도 최대값을 넘어 다음 attempt를 승인하지 않으며, 원장이 이미 앞섰으면 POST 없이 재시도 가능한 409로 끝낸다. preflight가 실행 중이거나 불명확한 target도 POST하지 않는다. Chat은 같은 target 요청에서 기존 접수 또는 terminal을 재생하고 다음 attempt를 만들지 않는다. API는 변경 불가능한 completed 또는 nonretryable failed terminal을 정확한 target으로 재생하며 새 provider 실행과 새 pair 용량을 만들지 않는다.

이전 FAILED target의 예약은 원격 settlement, `ABANDONED`, FREE_CHAT `COMPLETED` 중 하나로 실제 닫힘을 검증한 sweep에서만 해제한다. 종료 의도나 force/close 장벽만으로 해제하지 않는다. pair·행·활성 claim과 job·attempt·terminal 신원을 다시 확인해 늦은 새 접수를 보존한다. 기존 데이터의 attempt 공백은 추측하거나 POST로 메우지 않고 재시도 가능한 진단 오류로 fail closed한다. 이번 변경은 과거 공백을 자동 복구하지 않는다.

# Evidence

065 전의 로컬 합성 시험에서 Chat `ea8a6e5`, API `c918205`는 일반 100명 workload의 180/180턴과 high-100 workload의 800/800턴을 성공했으며 누락과 오류는 0이었다. high-100은 120초 동안 초당 6.667턴을 처리했고 서버 추가 지연 p95는 168.207ms, 전체 응답 p95는 676.830ms였다. 생성 0.5초와 평가 1초의 가짜 제공자를 사용했다.

초당 20턴 과부하 시험은 오류 parser 결함으로 실패했고, 누락된 앞쪽 참조가 뒤쪽 복구를 가리는 starvation을 발견했다. 후속 `faults100-065-01`도 실패했다. 총 630개 요청 중 55개가 실패했고 33개는 예상 밖 실패였다. disconnect 재시도에서 Chat은 attempt 2를 접수했지만 API 원장은 attempt 1을 `STREAMING`으로 유지해, API가 첫 `accepted`를 신원 불일치로 판단하고 `502 UPSTREAM_PROTOCOL_ERROR`를 반환했다. 이 결과는 065 통과 근거가 아니다.

065와 parser 수정 및 attempt-targeted retry를 포함한 동일한 live workload, 1,000명, 실제 provider 및 iOS는 아직 검증하지 않았다.

# Required Follow-up

migration 065를 애플리케이션보다 먼저 적용하고 기존 미완료 행의 복구 진행과 pair별 적체를 관찰한다. claim을 drain하고 스케줄 컬럼 제거를 허용하는 reader를 준비하기 전에는 downgrade하지 않는다. attempt-targeted retry 구현 뒤 `faults100-065-01`을 다시 실행해 같은 ID의 disconnect 재시도가 정확한 attempt로 수렴하는지 확인한다. 실제 provider 할당량과 iOS 재시도는 별도 운영 검증으로 확인한다.
