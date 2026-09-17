---
schema_version: "llmwiki-1.0"
id: "RAW-2026-09-18-RETIRE-RELATIONSHIP-AXES"
type: "raw"
title: "Retire relationship axes and run baseline plumbing"
description: "Task 4에서 은퇴한 쌍 단위 축 컬럼과 run 기준값 배관을 api-svc에서 제거한 구현 기록"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "johnhuh619"
tags:
  - "affinity"
  - "migration"
  - "schema"
  - "retirement"
related_docs:
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
  - "../../alembic/versions/080_retire_relationship_axes.py"
verification: "corroborated"
created_at: "2026-09-18"
updated_at: "2026-09-18"
ingested_into:
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
---
# Retire relationship axes and run baseline plumbing

## Context

Task 1 이후 쌍 단위 4축 누적은 멈췄고, chat-svc의 run 응답도 `relationship.axes`를
보내지 않는다. 그런데 api-svc에는 `member_character`의 네 누적 컬럼과 갱신시각,
`chat_run_finalization.affinity_base`, 그리고 이를 운반하는 `RunIdentity.affinity_base`가
남아 있었다. 특히 등록된 run을 재사용하는 빠른 경로가 `row.affinity_base is None`이면
원격 identity 조회로 빠지므로, 새 응답을 받는 모든 행에서 그 최적화가 죽어 있었다.

## Decision

- migration 080이 027이 만든 `member_character.affinity_familiarity`, `affinity_trust`,
  `affinity_comfort`, `affinity_attraction`, `affinity_updated_at`과 059가 만든
  `chat_run_finalization.affinity_base`를 삭제한다.
- downgrade는 값을 복구하지 않고 컬럼 모양만 되살린다. NOT NULL 정수 컬럼은 임시 0
  default로 기존 행을 채운 뒤 server default를 제거한다.
- `RunIdentity`와 등록·claim·lifecycle 배관에서는 기준값을 제거한다. 등록된 run은 행의
  member, character, stage identity만으로 재사용한다.
- `Settlement.axes`, `StoredSettlement.axes`, `LifecycleResult.axes`,
  `MemberStageSettlement.axes`와 `apply_settlement(..., axes=...)`는 과거 기록과 wire
  계약으로 유지한다. 새 정산은 쌍 단위 축을 누적하지 않는다.

## Implementation Notes

`chat_svc`는 run body에서 축을 기준값으로 해석하지 않고 stage identity만 만든다. 새 run을
등록하는 보조 경로도 baseline 이름을 버리고 identity 등록 역할만 남겼다. 관련 시험은
기준값 없는 레거시 행의 동작 대신 등록된 행 재사용, identity 복구, ledger axes 기록을
검증한다.

## Verification

- 마이그레이션 레인: 56건 통과.
- 전체 스위트: 1725건 통과, 117건 스킵.
- migration 080 upgrade: 삭제 컬럼 부재 확인.
- migration 080 downgrade: 컬럼 복원 및 server default 부재 확인.

## Accepted Risks

downgrade로 되살린 컬럼의 값은 원래 값을 복구하지 못한다. ADR-0020의 기존 본문은 사람의
판단이 필요한 모순으로 남겨 두고, contradiction blockquote에 080의 실제 삭제 사실만
추가했다.
