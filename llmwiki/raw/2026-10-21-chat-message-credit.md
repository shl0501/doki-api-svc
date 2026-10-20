---
schema_version: "llmwiki-1.0"
id: "RAW-CHAT-MESSAGE-CREDIT-20261021-001"
type: "raw"
title: "Chat Message Credit and Stage Retry Billing Check"
description: "Product directive to charge credits per user message in the girlfriend text chat room, and a check that every stage retry is charged"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "llmwiki"
  - "raw"
  - "credit"
  - "chat"
related_docs:
  - "../domains/credit-commerce.md"
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
verification: "corroborated"
created_at: "2026-10-21"
updated_at: "2026-10-21"
ingested_into:
  - "../domains/credit-commerce.md"
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
---
# Chat Message Credit and Stage Retry Billing Check

이 문서는 2026-10-21 대표 지시(채팅방 메시지 과금)와 기존 재도전 과금 확인의 원문 근거다.

## Raw Input

대표 지시: 여자친구가 되면 열리는 일반 글 채팅(채팅방, 통화 화면 아님)에서 사용자가 보내는 메시지마다 10 크레딧.

- 공개 설정 `price.chat_message_cost`, 시드 "10", 0 이면 끔.
- 메시지 하나당, 답을 만들기 전에 받는다. 메시지 단위로 멱등이다. 모자라면 답도 메시지도 남기지 않고 402.
- 통화 화면의 턴은 받지 않는다(분 과금이 이미 받는다). 게스트는 면제, 해외 무료는 기존 판정, 웹도 같은 규칙.

확인 요청: 스테이지 도전은 실패 뒤 재도전마다 받아야 하고, 무료는 `active` 통화로 돌아가는 이어하기뿐이어야 한다.

## Agent Notes

- 서버는 글 채팅에 단계 게이트를 두지 않는다(ADR-0015 의 `stage < 3` 403 은 구현된 적 없고 ADR-0020 이 게이트가 아니라고 정했다 —
  클라이언트만 막는다). 그래서 과금은
  단계가 아니라 "통화 밖 메시지" 로 가른다. 단계로 거르면 API 직접 호출이 공짜가 된다.
- 멱등 키: 스트림은 `client_message_id` 가 원장 키 칸(100자)보다 길 수 있어 턴 id(`chat-message:{turn_id}`)를 쓴다.
  같은 `client_message_id` 는 같은 턴이라 결과가 같다. 옛 `/messages` 는 메시지 id 가 없어 요청 id 를 쓴다.
- 앱은 메시지마다 새 `client_message_id` 를 만든다. 생성 전에 버린 턴(run 확보 실패)을 돌려주지 않으면 사용자가 다시
  보낼 때 또 낸다 — 그래서 미바인딩 턴을 지울 때 돌려준다.
- 웹은 통화 밖 글 채팅이 403 `TEXT_CHAT_DISABLED` 라 채팅방에서 보낼 수 없다. "웹도 같은 규칙" 은 지금 닿는 경로가 없다.
- 재도전 확인 결과: 통화 행이 `active` 로 되돌아가는 경로가 없고, 실패·포기·run 종료 뒤의 시작은 늘 새 행이라
  `call:{id}:start` 로 매번 받는다. 고칠 것이 없었고 회귀 테스트만 더했다.
- 반영: [Credit Commerce Domain](../domains/credit-commerce.md), [CONTRACT-0001](../contracts/CONTRACT-0001-conversation-send-message.md).
