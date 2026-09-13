---
schema_version: "llmwiki-1.0"
id: "RAW-STAGE-CONSOLIDATION-20260908-001"
type: "raw"
title: "Stage and Chapter Business Identity"
description: "User confirmation that stage and chapter are identical and stage is the canonical table"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "schema"
related_docs:
  - "../decisions/ADR-0019-stage-consolidation.md"
verification: "corroborated"
created_at: "2026-09-08"
updated_at: "2026-09-08"
ingested_into:
  - "../decisions/ADR-0019-stage-consolidation.md"
---
# Stage and Chapter Business Identity

## Raw Input

사용자가 stage와 chapter는 비즈니스적으로 완전히 동일하며 자유 통화와 특전도 동일하다고 확인했다. 표시 이름과 제목은 소비 용도가 다른 값이다. character_stage를 기준 테이블로 삼고 chapter 정보를 이관하도록 지시했다. 이번 범위는 DB와 api-svc·backoffice 내부 코드이며 외부 API 변경은 후속이다. 배포는 점검 중 일괄 전환을 선택했다.

## Agent Notes

025 마이그레이션은 이미 stage 번호 UNIQUE와 클립·미디어의 stage_id FK를 만들었으나 현재 ORM은 FK를 사용하지 않았다. 모델만 보고 제약이 없다고 한 초기 해석을 정정했다. 데이터 이관은 현재 코드가 사용하는 숫자를 기준으로 하며 UUID와 표시용 값을 보존한다.
