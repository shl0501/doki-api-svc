---
schema_version: "llmwiki-1.0"
id: "RAW-CHAT-HISTORY-RETRIEVAL-20260908-001"
type: "raw"
title: "Chat History Retrieval Simplification"
description: "User preference to recover committed chat by reading it instead of introducing a delivery worker for preservation"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "chat"
  - "history"
  - "service-boundary"
related_docs:
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
verification: "corroborated"
created_at: "2026-09-08"
updated_at: "2026-09-08"
ingested_into:
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
---
# Raw Input

사용자는 chat-svc에 신설한 결과 전달 워커에 대해, 이미 Chat에 저장된 대화를 다시 보여주려는 문제에 비해 워커 도입이 과도하다는 피드백을 공유했다. “단순화 하는게 좋을거 같긴 해. 사실 그냥 불러오면 되는 거긴 하니까”라고 조회 중심의 단순화 방향을 제시했다.

# Agent Notes

커밋된 대화 보존, API 이력 사본 갱신, 생성 상태 및 정산 처리를 분리해서 판단해야 한다. 현재 API가 전달 결과를 사용한다는 사실만으로 별도 전달 워커의 필요성을 입증할 수는 없다. Chat은 run별 저장 대화를 조회할 수 있지만 현재 API의 정수 메시지 ID, 통합 이력과 페이지 조회를 그대로 대체하는 계약은 아니다.

사용자는 후속 논의에서 대화 사본의 필요성과 추천 방향을 확인하고, Chat 원본을 직접 조회하는 방향에 동의했다. 새 스트리밍 본문 복제를 중단하되 API의 기존 메시지 ID·커서·사진·통화 기록을 보존하기 위해 참조 메타데이터를 유지한다. 과거 본문을 일괄 삭제하거나 기존 자동 정산과 공개 앱 계약을 축소하지 않는다.

# Required Follow-up

- 선택한 범위와 조회 계약을 ADR-0017에 반영했다. 새 본문은 Chat이 보유하고 API에는 참조와 중복 요청 식별값을 저장한다.
- 자동 정산 확인은 기존 API 작업자가 처리하며, 생성 요청을 보내기 전에 해당 run의 확인 의도를 기록한다.
- 전달 워커의 코드·실행 설정·새 큐 등록을 제거하되 과거 migration과 기존 테이블 데이터는 보존한다.
- 실제 배포와 기존 운영 worker의 종료는 별도의 운영 절차로 진행한다.
