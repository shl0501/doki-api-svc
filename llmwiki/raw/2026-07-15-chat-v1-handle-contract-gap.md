---
schema_version: "llmwiki-1.0"
id: "RAW-CHATV1-HANDLE-20260715-001"
type: "raw"
title: "Chat v1 Android-Backend Character Handle Contract Gap"
description: "Android derives the character handle from the display name; backend models name and handle as distinct columns — latent break beyond the single-character PoC"
status: "archived"
source_layer: "raw"
event_type: "review_constraint"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "johnhuh619"
tags:
  - "llmwiki"
  - "raw"
  - "chat"
  - "contract"
related_docs:
  - "../../docs/superpowers/specs/2026-07-15-character-chat-port-design.md"
  - "../../app/api/routes/conversations.py"
verification: "corroborated"
created_at: "2026-07-15"
updated_at: "2026-07-15"
ingested_into:
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
---
# Chat v1 Android-Backend Character Handle Contract Gap

chat-v1 최종 전체 브랜치 리뷰(2026-07-15)에서 확인된 크로스레포 계약 갭의 raw evidence다.

## Raw Input

- 안드로이드(frontend-and)는 `characterName.lowercase()`를 백엔드 `{character_ref}` 핸들로 사용한다
  (ChatRoom.kt, VideoCall.kt). characterName은 내비게이션으로 전달되는 **표시명**이다.
- 백엔드 `Character`는 `name`("비비안 로웬")과 `handle`("vivian")을 별도 컬럼으로 모델링한다.
- chat-v1은 안드로이드 샘플 데이터의 표시명이 "Vivian"(단일 ASCII 단어 == 핸들)이라서만 동작한다.
  표시명이 비ASCII·복수 단어이거나 핸들과 다른 캐릭터가 추가되는 순간 404로 깨진다.

## Agent Notes

두 레포 어느 쪽 태스크 리뷰도 이 심(seam)을 볼 수 없었고 최종 통합 리뷰에서만 드러났다.
Vivian 단일 캐릭터 PoC + E2E 검증 완료 상태이므로 머지 블로커는 아니다.

## Required Follow-up

- 두 번째 캐릭터 또는 실제 캐릭터 목록 API 연동 전에: 안드로이드 내비게이션에 표시명 대신
  **명시적 handle 필드**를 운반하도록 수정한다 (백엔드 GET /characters 응답의 handle 소비).
- 함께 처리할 백로그: persona loader가 파일 부재 시 raw FileNotFoundError → 500
  (두 번째 캐릭터 시드 시 같이 방어), VideoCallViewModel handle 인자 테스트,
  ChatTransportException에 상태코드/원인 포함(auth transport와 대칭화).
