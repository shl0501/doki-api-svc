---
schema_version: "llmwiki-1.0"
id: "RAW-RESUMABLE-CALL-20260922-001"
type: "raw"
title: "Resumable Video Call Decision"
description: "User decision to keep an unfinished call open across exits and resume the same call and chat-svc run until finalize or explicit abandon"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "call"
  - "chat-svc"
  - "resume"
related_docs:
  - "../decisions/ADR-0024-resumable-call.md"
verification: "corroborated"
created_at: "2026-09-22"
updated_at: "2026-09-23"
ingested_into:
  - "../decisions/ADR-0024-resumable-call.md"
---
# Resumable Video Call Decision

## Raw Input

사용자는 통화를 이탈해도 finalize 로 run 이 끝나지 않았다면 그 통화를 조회할 수 있어야 하고, 이전 대화를 갖고 있어야 하며, 재진입해 finalize 까지 수행할 수 있어야 한다고 결정했다. 후속 질문에 대해 이탈은 새 엔드포인트 `/calls/{id}/leave` 를 호출하고 `/abandon` 은 포기로 유지하며, 재진입 시 오프닝(turn 0)은 다시 읽지 않고, 이어하기에 기한을 두지 않기로 답했다.

## Agent Notes

chat-svc 는 run·전사를 영속 저장하고 `GET /v1/runs/{runId}` 로 전체 대화를 내주므로 변경이 필요 없다. 재진입을 새 판으로 만들던 곳은 api-svc `start_call` 의 "한 마디라도 했으면 기존 통화를 닫고 강제 정산" 분기 하나였고, 통화↔run 바인딩(`call_finalization_intent.run_id`)이 이미 있어 스키마 변경 없이 구현했다. 2026-08-31 "통화 재진입은 새 도전" 결정과 2026-09-07 "통화 이어하기는 추가하지 않는다"를 이 결정이 대체한다.

## Required Follow-up

iOS·Web 클라이언트가 이탈 시 `/leave` 를 부르고, `resumed` 응답이면 `GET /calls/{id}` 로 전사를 그리며 오프닝을 건너뛰고, 남은 턴 0이면 종료만 노출하도록 바뀌어야 실제 이어하기가 발생한다. 서버만 배포하면 지금 클라이언트는 이탈 때 여전히 abandon 을 보내므로 동작 변화가 없다.


## Approved Follow-up — 2026-09-23

사용자는 일시적 조회 실패로 묶인 run을 교체하는 결함과, 존재하지 않는 run의 정산을 무한 재시도하는 결함을 함께 해결하기로 승인했다. 404 은퇴는 run이나 통화 데이터를 삭제하는 뜻이 아니라 api-svc 작업을 중단하는 뜻이다. 반복 소실 확인 뒤 기록과 접수된 종료 요청을 보존하고 판정 없이 통화를 닫아 새 통화를 허용한다. `/end`의 영구 실패는 `409 CALL_RUN_CLOSED`로 전달하며 정산 성공을 만들지 않는다. 리뷰에서 발견한 `/end` 보호 장치의 무한 재시도와 정상 조회 뒤 남는 404 횟수도 같은 범위에서 수정했다.
