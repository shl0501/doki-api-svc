---
schema_version: "llmwiki-1.0"
id: "RAW-CHATV11-BUBBLE-SPLIT-20260715-001"
type: "raw"
title: "Chat v1.1 bubble split Task 1 intent"
description: "Chat response paragraph segmentation, per-segment persistence, and replies[] API contract intent"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "johnhuh619"
tags:
  - "llmwiki"
  - "raw"
  - "chat"
  - "contract"
  - "segmentation"
related_docs:
  - "../../docs/superpowers/plans/2026-07-15-chat-v1.1-bubble-split.md"
  - "../../app/services/character_chat/service.py"
  - "../../app/api/schemas/conversation.py"
  - "../../app/api/routes/conversations.py"
verification: "corroborated"
created_at: "2026-07-15"
updated_at: "2026-09-07"
ingested_into:
  - "../decisions/ADR-0009-reply-bubble-segmentation.md"
---
# Chat v1.1 bubble split Task 1 intent

이 문서는 chat-v1.1 bubble-split Task 1의 구현 의도를 보존하는 원문 근거다.

## Raw Input

- LLM 응답을 연속 개행 2개 이상 기준으로 분절하고 각 비어 있지 않은 segment를 strip한다.
- LLM 성공 이후에만 user 행과 모든 character segment 행을 같은 트랜잭션에서 저장하며, commit은 route가 수행한다.
- `last_chatting_id`는 마지막 character segment 행을 가리킨다.
- 기존 top-level `reply`와 `message_id`를 제거하고 `replies: [{message_id, reply}]`를 반환한다. `room_id`, `model`, `audio_media_key`, `video_media_key`는 top-level에 유지한다.
- 기존 테스트 커버리지는 삭제하지 않고 새 계약과 세그먼트 저장 개수에 맞게 갱신한다.

## Agent Notes

구현 결과는 `split_reply`, `ReplySegment`, `SendMessageResult.replies`, 세그먼트별 `ChattingHistory` 저장, `ReplyItem` 응답으로 반영됐다. LLM 실패 테스트는 history 행이 0개임을 유지하고, 서비스 테스트는 마지막 segment ID와 `last_chatting_id`의 일치를 검증한다.

현재 `llmwiki/contracts/`에는 conversation send 응답 계약 문서가 없어, 이 raw evidence를 현재 지식으로 승격하기 전에 별도 contract 문서를 추가할 필요가 있다.

## Required Follow-up

- `llmwiki/contracts/`에 chat send response contract를 추가하거나 기존 계약 문서가 생기면 이 근거를 합성한다.
- Android consumer가 `replies[]`를 소비하는 Task 2 결과와 cross-layer 계약을 확인한다.
