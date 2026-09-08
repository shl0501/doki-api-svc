---
schema_version: "llmwiki-1.0"
id: "RAW-CHAT-SLOT-AUTHORITY-READINESS-20260907-001"
type: "raw"
title: "Chat slot authority contradiction and integrated readiness boundary"
description: "Durable conflict and evidence record for slot creation authority, flexible authoring, current-catalog readiness, schema heads, and FREE_CHAT-only runtime eligibility"
status: "archived"
source_layer: "raw"
event_type: "conflict"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "johnhuh619"
tags:
  - "chat"
  - "character-onboarding"
  - "schema-ownership"
  - "readiness"
related_docs:
  - "../../docs/character-onboarding.md"
  - "../decisions/ADR-0017-conversation-progression-ownership.md"
verification: "corroborated"
created_at: "2026-09-07"
updated_at: "2026-09-07"
ingested_into:
  - "../../docs/character-onboarding.md"
---
# Chat slot authority contradiction and integrated readiness boundary

이 문서는 upstream-main 정합화에서 확인한 독립적인 slot 생성 권위 충돌과, 통합된 현재 운영 경계를
보존한다. 현재 동작의 기준은 각 저장소의 code와 test이며, 이 기록만으로 writer를 제거하지 않는다.

## Raw Input

- 현재 backoffice `create_character()` 경로는 character와 기본 chapter slot UID를 발급한다.
- ADR-0017 §8은 deploy seed가 slot을 만들고 backoffice는 그 내용을 동기화한다고 설명한다.
- 두 경로는 모두 현재 tree에 남아 있으며, 별도 소유권 결정 없이 어느 경로도 제거하지 않았다.
- 3+1은 기본 생성 template다. 통합된 schema/sync와 backoffice validator는 고정 개수나 번호별 stage 표를 강제하지 않고, nonempty contiguous ledger, UID, mode와 nullable turn limit, known stage와 predecessor continuity를 검증한다.
- `chatReady`는 현재 catalog의 read-only 진단이다. 미검증 상태는 false이며 `chatEnabled`와 `isActive`를 자동 변경하지 않는다.
- FREE_CHAT-only 저작과 발행은 가능하지만, fresh owner의 첫 call은 owner history 또는 prior-call archive가 없으면 `CHAPTER_LOCKED`다.
- 최종 owner head는 api-svc `057_drop_stage_opening_columns`와 chat-svc `0007_authoring_workspace`다. live RDS 상태는 이 작업에서 확인하지 않았다.

## Agent Notes

slot 생성 권위는 architecture/product 결정을 요구하는 미해결 conflict다. 편성 정책, readiness 진단과
FREE_CHAT runtime eligibility는 code/test로 확인된 현재 계약이므로 온보딩 문서에 합성했다. platform
`057` downgrade는 column만 복원하고 삭제된 값은 복구하지 못한다.

## Required Follow-up

- slot 생성의 단일 권위와 seed의 역할을 별도 ADR 결정으로 확정해야 한다.
- rollout 직전에 두 owner schema head와 구 authoring migration의 미배포 전제를 확인해야 한다.
- fresh-user FREE_CHAT-only 첫 call이 제품 요구라면 별도 runtime/product 변경을 승인해야 한다.
