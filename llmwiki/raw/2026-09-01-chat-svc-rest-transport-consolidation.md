---
schema_version: "llmwiki-1.0"
id: "RAW-CHAT-SVC-REST-TRANSPORT-20260901-001"
type: "raw"
title: "chat-svc REST transport consolidated into ChatSvcRest with lifespan-shared client"
description: "chat_svc.py scattered HTTP assembly (8 per-call clients, 3-way base URL, unquoted run_id) consolidated into ChatSvcRest; separate lifespan REST client, module setter injection, None-contract preserved"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "pending"
owners:
  - "johnhuh619"
tags:
  - "chat-svc"
  - "http-client"
  - "layering"
related_docs:
  - "../decisions/ADR-0006-pragmatic-layered.md"
verification: "corroborated"
created_at: "2026-09-01"
updated_at: "2026-09-01"
ingested_into: []
---
# chat-svc REST transport consolidated into ChatSvcRest with lifespan-shared client

이 문서는 아직 wiki에 합성되지 않은 원문 근거다.

## Raw Input

`app/services/character/chat_svc.py`(chat-svc REST 위임)의 HTTP 호출부가 흩어져 있었다:

- 매 호출 `httpx.AsyncClient` 생성 8곳 (조회용 3초 6곳, 정산·턴용 45초 2곳)
- base URL 조립 3중 (`journey_stage` 인라인, `_base()`, `base_or_empty()`) — `base_or_empty()`는 미설정 시 빈 문자열을 돌려줘 상대 URL 예외가 났고, 그 예외가 삼켜져 `_is_usable`이 "쓸 수 있다"로 왜곡되는 잠재 버그
- 헤더 조립 2중, SSE 쪽(`chat_stream/upstream.py`)과 달리 `run_id`를 URL 인코딩하지 않는 비대칭

2026-09-01 이를 `app/services/character/chat_svc_http.py`의 `ChatSvcRest`로 통합했다. 결정 사항:

- **별도 REST 클라이언트**: SSE 공유 클라이언트는 재사용하지 않는다. SSE 풀은 `validate_security_settings`가 스트림+복구 수만큼 커넥션을 보장하는 전용 풀이고, 기본 타임아웃도 `read=None`이라 REST에서 오버라이드가 한 곳이라도 빠지면 무한 대기가 된다. lifespan이 REST 전용 클라이언트(기본 3초, `max_connections=20` 하드코딩 — 설정 표면을 늘리지 않음)를 하나 더 만든다.
- **모듈 setter 주입**: 호출부 3곳(`relationship`, `character_chat/service`, `conversation/service`)이 Request 없는 순수 서비스 계층이라 `app.state` 경로가 없다. lifespan이 `chat_svc.set_transport(ChatSvcRest(client, settings))`를 꽂고 종료 때 None으로 뽑는다. 미주입 컨텍스트(테스트, lifespan 밖)는 요청마다 일회용 클라이언트 폴백 — 예전의 매 호출 생성과 같은 수준.
- **None-계약 유지**: 공개 함수의 "실패 시 None" 반환 계약과 바깥 try/except는 그대로 두고, 전송(URL·헤더·타임아웃·`httpx.HTTPError`→None)만 `ChatSvcRest`로 모았다. SSE 쪽처럼 예외(`ChatStreamUnavailable`)를 던지는 전환은 범위 밖.
- **와이어 변경 2건**: run_id·slug·chapter_id를 `quote(..., safe='')`로 인코딩(SSE 쪽과 규약 일치, 실질 no-op), GET 요청에서 `Content-Type: application/json` 헤더 제거(본문 없는 요청이라 계약상 무해).
- 덤: `_resets`·`_finalizes` 배경 태스크 레지스트리에 done-callback `_reap`을 붙여 예외 로깅과 완료 키 정리를 통일 — 이전에는 `_finalizes`가 예외를 안 남기고, 양쪽 다 끝난 태스크 키가 프로세스 수명 동안 누적됐다.

## Agent Notes

- 관찰: `app/api/routes/conversation_stream.py`의 `ensure_run` 호출부가 `ChatStreamUnavailable`을 잡지만 `chat_svc`는 그 예외를 절대 던지지 않는다 — 죽은 except. 예외 계약 전환 시 살려 쓸 수 있다.
- 대규모 `clients/` 전면 축(카카오/FCM/S3/TTS 이관)은 ADR-0006 실용주의에 따라 하지 않기로 한 기존 결정의 축소판 실행이다. 같은 패턴이 다른 외부 연동에 반복되면 그때 ADR로 합성한다.
- chat-svc 연동 자체(backend2 ↔ chat-svc 내부 계약: `X-User-Id`/`X-RQC-Internal-Token`, `/v1/me/characters/{slug}/journey`, `/v1/runs/{run_id}` 계열)를 다루는 wiki 문서는 아직 없다 — CONTRACT 후보.

## Required Follow-up

- 같은 주입 패턴이 다른 외부 연동에 반복 적용되는 시점에 ADR 합성 판단
- backend2 ↔ chat-svc 내부 API 계약의 CONTRACT 문서화 여부 판단
