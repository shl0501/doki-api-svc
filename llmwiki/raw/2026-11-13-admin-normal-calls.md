---
schema_version: "llmwiki-1.0"
id: "RAW-ADMIN-NORMAL-CALLS-20261113-001"
type: "raw"
title: "Admin Normal Calls"
description: "Admin account enters normal calls for newly added characters without changing presentation characters"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "call"
  - "admin"
related_docs:
  - "../decisions/ADR-0024-resumable-call.md"
verification: "corroborated"
created_at: "2026-11-13"
updated_at: "2026-11-13"
ingested_into:
  - "../decisions/ADR-0024-resumable-call.md"
---
# Admin Normal Calls

## Raw Input

- 사용자는 관리자 계정에서 새로 추가되는 캐릭터도 항상 통화하기로 표시하고 실제 일반 통화로 바로 들어가도록 요청했다.
- 후속 요청으로 별도 시연의 서지안·일론 화면과 통화 경로는 변경 대상에서 제외했다.
- 일반 사용자에게는 기존 동작을 유지한다.

## Agent Notes

- 인증된 회원 행으로 관리자 여부를 판정한다. 요청 본문의 이메일이나 캐릭터 ID 목록으로 권한을 결정하지 않는다.
- 일반 통화 챕터를 통화에 고정하며 관계 단계는 올리지 않는다. 예전 미션 판은 기존 포기·정리 경로를 거친다.
- 일반 통화 챕터·음성·대화 콘텐츠의 준비 여부는 여전히 요구된다. 준비되지 않은 캐릭터를 미션으로 대체하지 않는다.

## Required Follow-up

- 내부 Android 배포와 실제 기기 확인은 릴리스 기록에서 추적한다.
