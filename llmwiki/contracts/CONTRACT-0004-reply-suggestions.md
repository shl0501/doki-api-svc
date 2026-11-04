---
schema_version: "llmwiki-1.0"
id: "CONTRACT-0004"
type: "contract"
title: "Reply Suggestions API Contract"
description: "Read-only ownership and bounded suggestions for committed conversation turns"
status: "draft"
owners:
  - "johnhuh619"
tags:
  - "chat"
  - "api"
  - "contract"
applies_to:
  - "app/api/routes/conversation_suggestions.py"
  - "app/services/conversation/reply_suggestions.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-09-20-reply-suggestions.md"
related_docs:
  - "CONTRACT-0001-conversation-send-message.md"
verification: "inferred"
created_at: "2026-09-20"
updated_at: "2026-11-04"
---
# Reply Suggestions API Contract

## Boundary

`POST /api/v1/conversations/{character_ref}/turns/{turn_id}/reply-suggestions`는 `{}`만 받는다.
같은 경로의 GET은 저장 결과만 읽는다. body의 runId·userId·model·prompt·basedOnTurnNo와
query parameter는 받지 않는다. 기존 스트림 회원 인증을 재사용한다.

## Ownership

회원·캐릭터·opening/message operation·run binding을 원장에서 읽고, 해당 clientMessageId의
chat-svc READY terminal에서 정확한 turnNo를 얻는다. 현재 run의 마지막 turnNo로 대신하지 않는다.
추천 요청은 room·call·run·user message를 만들거나 opening을 재시도하지 않는다. 타인 turn과
존재하지 않는 turn은 모두 404다. 미확정 응답은 409 `TURN_NOT_READY`다.
이보다 먼저 캐릭터 접근을 확인한다(`require_character_ref`). 없는 캐릭터는 404, 이 회원이 열 수
없는 성인 캐릭터는 403(`detail.code`)이다.

## Response

응답은 `turnId`, `runId`, `basedOnTurnNo`, `status`, `suggestionSetId`,
`suggestions[{id,text}]`, `reasonCode`, `retryAfterMs`를 가진다. ready는 정확히 세 개이며
status는 not_requested·generating·ready·disabled·stale·unavailable이다. POST generating은
202, 그 외 정상 결과는 200이다. 모든 응답은 `Cache-Control: no-store`다.

`CHAT_REPLY_SUGGESTIONS_ENABLED`는 기본 false이며, 꺼져 있으면 소유권 확인 후 disabled를
반환한다. 여자친구 단계(`GIRLFRIEND_STAGE`) 이상인 캐릭터도 upstream을 부르지 않고 disabled를
반환한다. generation 조회와 추천 호출의 전체 upstream budget은 2초다. transport 실패는
503으로 바꾸며 raw provider 오류를 전달하지 않는다. 프로세스당 추천 요청은 최대 32개다.

## Client Behavior

오프닝과 모든 확정 캐릭터 응답 뒤에 요청한다. POST 202·응답 유실·503이면 최초 요청부터
3초 이내에서 GET으로만 확인한다. GET generating일 때만 계속 조회하며 not_requested와
unavailable이면 멈춘다. 새 입력 전송·화면 이탈·챕터 전환·종료 때 이전 추천을 숨긴다.
추천 선택은 입력창만 채우며 자동 전송하거나 점수를 변경하지 않는다.
