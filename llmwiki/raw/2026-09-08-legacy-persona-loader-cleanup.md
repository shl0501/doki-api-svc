---
schema_version: "llmwiki-1.0"
id: "RAW-LEGACY-PERSONA-CLEANUP-20260908-001"
type: "raw"
title: "Legacy Persona Loader Cleanup"
description: "Approved removal of unused runtime file loaders and relocation of persona test fixtures"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "chat"
related_docs:
  - "../decisions/ADR-0008-character-chat-port.md"
verification: "corroborated"
created_at: "2026-09-08"
updated_at: "2026-09-08"
ingested_into:
  - "../decisions/ADR-0008-character-chat-port.md"
---
# Legacy Persona Loader Cleanup

## Raw Input

사용자는 미사용 파일 조사에서 제시한 로더 두 개와 Vivian JSON 두 개의 정리를 승인했다.
로더는 앱 진입점에서 사용하지 않고 테스트에서만 참조했다. JSON은 테스트 fixture로
이동하여 프롬프트와 렌더러 검증 데이터를 보존한다.

## Agent Notes

ADR-0008의 파일 기반 설명과 현재 DB 기반 코드가 어긋남을 조사에서 알렸다.
사용자의 정리 승인에 따라 ADR에 현재 구현 설명을 추가하고 미사용 설정도 제거했다.
과거 이식 계획은 당시 기록으로 보존한다.

## Required Follow-up

- 관련 테스트와 wiki 검증으로 참조 및 fixture 이동을 확인한다.
