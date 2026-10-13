---
schema_version: "llmwiki-1.0"
id: "RAW-UNIFIED-ACCOUNT-LOCALE-20261012-001"
type: "raw"
title: "Server-compatible Unified Account Locale Plan"
description: "User requests a server-compatible plan to unify account language while preserving existing clients and session locale pins"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "pending"
owners:
  - "TBD"
tags:
  - "member"
  - "locale"
  - "compatibility"
related_docs:
  - "../decisions/ADR-0023-account-content-locale.md"
  - "../decisions/ADR-0025-character-voice-language.md"
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
verification: "corroborated"
created_at: "2026-10-12"
updated_at: "2026-10-12"
ingested_into: []
---
# Server-compatible Unified Account Locale Plan

## Raw Input

사용자는 화면을 힌디어로 바꾼 뒤 영상통화에서 보낸 채팅에 한국어 답변이 오는 원인을 조사하도록 요청했다. `content_locale`과 `preferred_locale`을 독립 설정으로 두는 구조에 의문을 제기하고 변경 규모를 물었다. 기존 API·컬럼을 유지하며 서버에서 계정 언어를 통합하는 첫 번째 접근의 계획을 요청했고, 관련 저장소를 먼저 원격 main으로 갱신하도록 지시했다.

조사에서는 저장된 힌디어 화면 언어와 한국어 콘텐츠 언어가 함께 있었고, 해당 통화의 요청과 세션에도 한국어가 고정된 사실을 확인했다. 힌디어 콘텐츠는 존재했으나 대상 환경의 힌디어 Voice 매핑은 없었다. 설치된 특정 앱의 버전과 당시 요청 실패는 확정하지 않았다.

## Agent Notes

기존 ADR-0023과 테스트는 두 설정의 독립성을 요구한다. 현재 코드의 오류만 고치는 작업이 아니라 사용자의 단일 언어 선택 의도에 맞춰 그 규칙을 변경하는 계획이다. 이번 세션에서는 기존 ADR의 현재 동작을 완료된 새 계약으로 바꾸지 않았다.

계획은 명시적인 `preferred_locale` 우선, NULL일 때 기존 콘텐츠 코드 보존, 두 컬럼의 원자적 저장, 공통 조회와 조건부 데이터 보정을 제안한다. 기존 세션 고정값과 Voice 누락 409는 유지한다. 앱의 기존 요청 형식을 지원하므로 새 앱 배포를 선행 조건으로 삼지 않는다.

관련 원격 main을 갱신한 뒤 [설계](../../docs/superpowers/specs/2026-10-12-unified-account-locale-design.md)와 [구현 계획](../../docs/superpowers/plans/2026-10-12-unified-account-locale.md)을 작성했다. 제품 코드 수정, 운영 데이터 적용, 배포는 이 이벤트의 완료 사실에 포함하지 않는다.

## Required Follow-up

- 구현 단계에서 두 설정의 독립성을 확인하던 테스트를 새 계약의 회귀 테스트로 명시적으로 바꾼다.
- 구현과 검증이 끝난 뒤 ADR-0023·0025·0029와 운영 안내에 새 계약을 합성한다.
- 힌디어 Voice 발행과 대상 캐릭터 매핑을 검증한 뒤 실제 영상통화 수용 검증을 수행한다.
- 합성을 마친 뒤에만 이 raw의 `synthesis_status`와 `ingested_into`를 갱신한다.
