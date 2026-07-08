---
schema_version: "llmwiki-1.0"
id: "RAW-SHORT-TOPIC-YYYYMMDD-001"
type: "raw"
title: "Raw source title"
description: "Raw source description"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "pending"
owners:
  - "johnhuh619"
tags:
  - "llmwiki"
  - "raw"
related_docs: []
verification: "corroborated"
created_at: "YYYY-MM-DD"
updated_at: "YYYY-MM-DD"
ingested_into: []
---
# Raw source title

이 문서는 아직 wiki에 합성되지 않은 원문 근거다.

## Raw Input

원문 요청, 조사 결과, review 제약, root cause, conflict 내용을 간결하게 보존한다. 전체 transcript나 full shell log를 붙이지 말고 durable signal만 남긴다.

## Agent Notes

agent가 판단한 `event_type`, 관련 문서, 충돌 가능성, synthesis target, follow-up을 기록한다.

## Required Follow-up

- 관련 wiki 문서 확인
- synthesis 필요 여부 판단
- 완료 후 `synthesis_status`와 `ingested_into` 갱신
