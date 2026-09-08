---
schema_version: "llmwiki-1.0"
id: "ADR-0019"
type: "decision"
title: "Character Stage Consolidation"
description: "Consolidate chapter identity and content into character_stage while preserving external chapter contracts"
status: "draft"
owners:
  - "TBD"
tags:
  - "schema"
  - "stage"
applies_to:
  - "app/models/character/character_stage.py"
  - "alembic/versions/062_stage_consolidation.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-09-08-stage-consolidation.md"
related_docs:
  - "ADR-0017-conversation-progression-ownership.md"
  - "ADR-0016-clip-stage-sets.md"
verification: "corroborated"
created_at: "2026-09-08"
updated_at: "2026-09-08"
---
# Decision

character_stage를 플레이 단계의 유일한 원장으로 삼고 character_chapter를 통합한다. 자유 통화와 특전은 동일하다. display_name과 title은 별도 용도의 속성으로 유지한다. 단계의 ID·UUID는 콘텐츠 수정으로 바꾸지 않는다.

# Storage and Ownership

클립·배치·소개 페이지는 단계 FK를 사용한다. 기존 stage_id는 오래된 값일 수 있으므로 캐릭터와 숫자 단계로 재매핑한다. 기존 숫자 기반 자산 key와 표시 순서는 보존한다. 회원 진행은 cleared_stage_count에 남고 정산 run_id UNIQUE로 중복 반영을 막는다.

제목·목표·턴 예산·리비전은 chat-svc 콘텐츠를 동기화한다. 이 동기화는 api-svc의 표시 이름·소개·운영 메모를 변경하지 않는다. 내부 MISSION은 외부 CHAPTER로 변환하며 외부 chapterUid는 내부 stage_uid와 같은 UUID다.

# Migration and Recovery

061은 점검 중 데이터 보존 이관이다. 사전 점검 실패 시 변경하지 않는다. 정확한 run UUID가 있는 통화만 단계 FK를 채우고, 식별 불가 과거 통화는 미션 값과 NULL FK를 보존한다. 종료 작업의 settlement JSON도 키를 이관한다. 자동 downgrade 대신 점검 백업과 이전 버전을 함께 복원한다.

# Evidence

- [마이그레이션](../../alembic/versions/062_stage_consolidation.py)과 [PostgreSQL 테스트](../../tests/migrations/test_stage_consolidation_migration.py)가 이관·실패 원자성을 검증한다.
- [운영 절차](../../docs/stage-consolidation.md)에 적용·복구와 외부 계약 후속 범위를 기록한다.
