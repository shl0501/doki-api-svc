---
schema_version: "llmwiki-1.0"
id: "RAW-WEB-CHARACTER-CALLS-20261016-001"
type: "raw"
title: "Web Character Calls"
description: "Request to open calls for all web characters, with the existing chat and voice readiness limits"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "web"
  - "character"
  - "call"
related_docs:
  - "../contracts/CONTRACT-0002-explore-feed.md"
verification: "corroborated"
created_at: "2026-10-16"
updated_at: "2026-10-16"
ingested_into:
  - "../contracts/CONTRACT-0002-explore-feed.md"
---
# Web Character Calls

## Raw Input

사용자 요청: "그 웹에서 캐릭터들 다 통화 뚫어놔". 웹에 보이는 캐릭터의 통화 제한을 풀어 달라는 뜻이다.

## Agent Notes

기존 계약은 `call_enabled` 하나로 통화를 막는다. 웹에서 `chat_enabled`가 켜진 캐릭터는 통화 플래그가 꺼져 있어도 통화를 열도록 요청을 반영했다. `chat_enabled=false`인 캐릭터는 대화 생성 API가 거절하므로 버튼만 열면 실패한다. 이 캐릭터들의 콘텐츠·언어별 음성 준비는 별도 발행 작업이 필요하다.
