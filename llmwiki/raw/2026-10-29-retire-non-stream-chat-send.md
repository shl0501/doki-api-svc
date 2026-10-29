---
schema_version: "llmwiki-1.0"
id: "RAW-RETIRE-NON-STREAM-CHAT-SEND-20261029-001"
type: "raw"
title: "Retire the Non-stream Chat Turn POST"
description: "User decision to retire POST /api/v1/conversations/{character_ref}/messages together with its chat photo attachment and mp3 synthesis, leaving messages:stream as the only chat turn entry"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "llmwiki"
  - "raw"
  - "chat"
  - "contract"
  - "credit"
related_docs:
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
  - "../domains/credit-commerce.md"
verification: "corroborated"
created_at: "2026-10-29"
updated_at: "2026-10-29"
ingested_into:
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
  - "../domains/credit-commerce.md"
---
# Retire the Non-stream Chat Turn POST

이 문서는 비스트림 채팅 턴 입구를 은퇴한 사용자 결정의 원문 근거다.

## Raw Input

- 채팅 턴 입구가 둘이었다. 스트림 `POST /api/v1/conversations/{ref}/messages:stream`(정본)과 비스트림 `POST /api/v1/conversations/{ref}/messages`.
- 사용자 확정: 비스트림 POST 를 은퇴한다. 그 경로에만 있던 채팅방 사진 첨부(`plan_photo`)와 mp3 합성(`synthesize_reply`)도 함께 걷는다. 이력 GET 과 이미 저장된 사진 행 처리(잠금 해제·`chatting_media` 읽기)는 남긴다.
- 지운 경로의 POST 는 FastAPI 기본 405 다. 410 같은 별도 응답은 만들지 않는다.
- 클라이언트(frontend)는 별도 PR 에서 비스트림 POST 폴백을 이미 걷었다.
- 배경 버그(api-svc 구조 점검 F19 §4 ⑤): 비스트림 경로는 확정이 서비스 commit 과 라우트 commit 으로 갈려, 위임 성공 뒤 라우트 commit 이 실패하면 메시지 값 미환불·이력 없음·chat-svc 에는 턴 있음이 된다. 입구를 하나로 만들어 이 종류를 없애는 것이 목적이다.

## Agent Notes

- 입구 하나 원칙의 사례다. 같은 기록(채팅 턴)을 세우는 경로가 둘이면 확정 경계도 둘이 된다.
- 함께 죽은 코드: `chat_svc.send_turn`(REST 턴 위임), `character/playback.py`(사진 무드), `services/tts` 와 `TTS_*` 설정, `chat_billing.request_key`.
- 남긴 것: 운영 설정 `photo.cooldown_turns`(`app_config` 행)는 읽는 코드가 없어졌지만 행을 지우려면 마이그레이션이 필요해 사용자 순서 결정에 맡겼다.

## Required Follow-up

- `photo.cooldown_turns` 행과 그 `AppSetting` 정의를 지울 마이그레이션 순서를 사용자가 정한다.
- 배포 전에 frontend 의 폴백 제거가 운영에 나갔는지 확인한다.
