---
schema_version: "llmwiki-1.0"
id: "RAW-MODERATION-ROUTER-20260901-001"
type: "raw"
title: "Moderation router registration gap and service-level commit conflict"
description: "routes/moderation.py was never included in router.py; fixing it surfaced a code/wiki conflict with ADR-0006 commit-at-route rule"
status: "archived"
source_layer: "raw"
event_type: "conflict"
sensitivity: "normal"
synthesis_status: "pending"
owners:
  - "johnhuh619"
tags:
  - "moderation"
  - "routing"
  - "layering"
related_docs:
  - "../decisions/ADR-0006-pragmatic-layered.md"
verification: "corroborated"
created_at: "2026-09-01"
updated_at: "2026-09-01"
ingested_into: []
---
# Moderation router registration gap and service-level commit conflict

이 문서는 아직 wiki에 합성되지 않은 원문 근거다.

## Raw Input

- `app/api/routes/moderation.py`(신고·차단 엔드포인트 4개)가 커밋 380f4dc에서 모델·서비스·노출 필터와 함께 추가됐지만 `app/api/router.py`에 한 번도 include 되지 않았다(`git log -S"moderation" -- app/api/router.py` 결과 0건). 그동안 `services/moderation.py`의 `blocked_character_ids`는 explore·shorts 목록 필터로 살아 있어, "차단을 만들 수 없는데 차단 필터는 도는" 상태였다. 사용자가 누락(버그)으로 확정, 2026-09-01 등록 수정.
- 수정 중 발견한 코드↔위키 충돌: `app/services/moderation.py`의 `block_character`/`unblock_character`/`create_report`가 **서비스 안에서 `db.commit()`** 한다. [ADR-0006](../decisions/ADR-0006-pragmatic-layered.md)의 "커밋은 라우트(요청 경계)에서 수행한다"와 어긋난다. 대조: follows는 서비스가 결과를 반환하고 라우트가 commit 한다(`app/api/routes/follows.py`).

## Agent Notes

- `event_type: conflict`. 등록 수정 커밋에서는 동작 보존을 위해 commit 위치를 옮기지 않았다 — 옮기면 `block_character`의 IntegrityError 멱등 처리(rollback) 위치도 함께 이동해야 해서 별도 작업이 맞다.
- `docs/api-spec.html`에는 moderation 엔드포인트 명세가 없어 "명세는 있는데 미서빙" 문제는 없음.
- synthesis target: ADR-0006에 예외 기록 또는 services/moderation.py 정리(라우트 commit으로 이동) 중 사람 결정 필요.

## Required Follow-up

- services/moderation.py의 commit 위치를 ADR-0006에 맞출지 사람 결정
- 결정 후 `synthesis_status`와 `ingested_into` 갱신
