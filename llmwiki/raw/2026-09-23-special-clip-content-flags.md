---
schema_version: "llmwiki-1.0"
id: "RAW-SPECIAL-CLIP-FLAGS-20260923-001"
type: "raw"
title: "Special clip paid and adult content flags"
description: "User request to store per-special-clip paid and adult display classifications in the database"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "johnhuh619"
tags:
  - "llmwiki"
  - "raw"
  - "character-clip"
  - "content-access"
related_docs:
  - "../decisions/ADR-0014-character-clip-asset-placement.md"
  - "../domains/content-access.md"
  - "../domains/credit-commerce.md"
verification: "corroborated"
created_at: "2026-09-23"
updated_at: "2026-09-23"
ingested_into:
  - "../decisions/ADR-0014-character-clip-asset-placement.md"
  - "../domains/content-access.md"
  - "../domains/credit-commerce.md"
---
# Special clip paid and adult content flags

## Raw Input

기존 특별행동 영상을 분류·검수하는 흐름에서, 영상별 유료 콘텐츠와 성인 콘텐츠 여부를 DB에 저장하고 표시해야 한다.

## Agent Notes

- 신규 `character_clip`과 레거시 `character_action` 자산 단위에 `action_category=aegyo|touch|sexy|private`, `access_tier=free|paid`, `audience_rating=ALL|ADULT`를 추가한다. 분류 전 일반 클립은 `action_category=NULL`이다.
- 기존 영상은 기존 노출 계약을 보존하도록 `free`/`ALL`로 백필한다.
- 이번 범위는 분류·표시 메타데이터다. 클립별 가격·구매 entitlement·URL 보호와 클립별 성인 접근 차단은 후속 정책과 구현이 필요하다.
- 재생성·재업로드가 운영자가 정한 분류를 덮어쓰지 않도록, 생략된 필드는 기존 값을 보존한다.
- 브라우저 검수 페이지에서 사용자가 마친 종류 수정값은 내보내서 영상 식별자별 DB 초기값으로 반영한다.
- `touch`(연인 터치)와 `aegyo`(애교)는 별도 분류로 유지하되, 이번 검수에서 기존 `touch` 28편은 운영자가 모두 `aegyo`로 재분류했다.
- 박세라 `다리 벌려 앉기`와 `끈 내리기`만 `paid`·`ADULT`로 초기화하고, 나머지 특별행동은 `free`로 둔다.
- 최종 120편 분포는 `aegyo=78`, `sexy=40`, `private=2`, `touch=0`이다. `touch=0`은 분류 제거가 아니라 현재 자산 검수 결과다.

## Required Follow-up

- 클립별 판매 단위·가격·entitlement 모델 결정
- `ADULT` 클립을 어느 진입점에서 숨기고 차단할지 결정
