---
schema_version: "llmwiki-1.0"
id: "RAW-TURN-OBSERVATION-20261009-001"
type: "raw"
title: "Per-turn camera observation pass-through"
description: "User directive on 2026-10-09 that api-svc validates the on-device observation contract v1 per user turn and forwards it to chat-svc without persisting it"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "chat"
  - "contract"
  - "observation"
related_docs:
  - "../contracts/CONTRACT-0005-turn-observation.md"
verification: "corroborated"
created_at: "2026-10-09"
updated_at: "2026-10-09"
ingested_into:
  - "../contracts/CONTRACT-0005-turn-observation.md"
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
---
# Per-turn camera observation pass-through

이 문서는 2026-10-09 온디바이스 관찰 계약 v1 의 api-svc 몫을 구현하라는 요청의 원문 근거다.

## Raw Input

- 정본 계약은 ondevice-observation-handoff `docs/ondevice-observation/observation-contract-v1.json`(+ 같은 폴더의 md)이다. api-svc 는 필요한 부분(공개 키, kind, 필드·범위, 한도)만 레포에 옮겨 둔다.
- 스트림 턴 요청에 선택 필드 `observation` 을 받는다. 항목의 모르는 키·필드나 범위 위반은 그 항목만, 틀린 `v`·모양은 관찰 전체를 버린다. 관찰 때문에 턴을 422 로 막지 않는다.
- 직렬화한 원본이 2048 바이트를 넘으면 버린다. `camera != "on"` 이거나 남은 항목이 없으면 관찰이 없는 것으로 다룬다.
- `status.multiple_people` 이 있으면 그 항목만, `presence.absent` 가 있으면 몸에 관한 항목을 서버에서도 지운다.
- 검사를 통과한 것만 chat-svc 스트림 요청에 같은 v1 모양(snake_case)으로 `observation` 키에 싣는다. 없으면 키를 싣지 않는다.
- 원장(chat_stream_turn 의 user_message·fingerprint), 이력, 로그 어디에도 남기지 않는다. 같은 client_message_id 의 재시도가 다른 관찰을 실을 수 있으므로 fingerprint 는 메시지만으로 정해진다.
- 옛 `POST /messages` 는 단순하면 같이 넘긴다. opening 요청은 바꾸지 않는다.

## Agent Notes

- chat-svc `SendMessageBody` 는 `extra="forbid"` 가 아니라서, chat-svc 가 렌더링을 배포하기 전에 api-svc 가 먼저 넘겨도 조용히 무시된다(2026-10-09 chat-svc `f4a4bbe` 기준).
- 계약의 `presence.absent` 규칙은 요청에 적힌 face·hand·hands·body·head·position 에 eyes·brows 까지 포함한다. 계약 쪽을 따랐다.
- 합성 대상: [CONTRACT-0005](../contracts/CONTRACT-0005-turn-observation.md).

## Required Follow-up

- 계약에 키가 더해지면 `app/services/chat_stream/observation_contract.json` 과 `tests/test_turn_observation.py` 의 키 목록을 같이 갱신한다(배포 순서: chat-svc 문구 → api-svc 허용 목록 → iOS).
