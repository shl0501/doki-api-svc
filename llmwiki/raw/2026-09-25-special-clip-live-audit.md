---
schema_version: "llmwiki-1.0"
id: "RAW-SPECIAL-CLIP-LIVE-AUDIT-20260925-001"
type: "raw"
title: "Special clip live classification audit"
description: "Post-deployment audit that found and classified twelve legacy special actions still relying on client fallback"
status: "archived"
source_layer: "raw"
event_type: "evidence"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "johnhuh619"
tags:
  - "llmwiki"
  - "raw"
  - "character-action"
  - "deployment-audit"
related_docs:
  - "../decisions/ADR-0014-character-clip-asset-placement.md"
verification: "corroborated"
created_at: "2026-09-25"
updated_at: "2026-09-25"
ingested_into:
  - "../decisions/ADR-0014-character-clip-asset-placement.md"
---
# Special clip live classification audit

## Raw Input

특별행동 분류 배포 후 모든 dev 캐릭터의 `GET /api/v1/characters/{id}/special-clips` 응답을 확인했다.

## Agent Notes

- 이서연(`character_id=2`)의 레거시 `character_action` 12개는 `action_category=NULL`이었다.
- 웹·iOS·Android는 알 수 없는 레거시 행동을 `aegyo`로 폴백하므로 화면 분류는 애교였지만 DB 분류가 정본이라는 계약과 어긋났다.
- 해당 12개를 후속 migration 095에서 `aegyo`로 백필한다.
- 이를 포함한 현재 특별행동 자산 분포는 `aegyo=90`, `sexy=40`, `private=2`, `touch=0`으로 총 132편이다.

## Required Follow-up

- 새 레거시 `character_action`을 생성할 때 `action_category`가 비어 있지 않은지 백오피스 검수에서 확인한다.
