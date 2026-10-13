---
schema_version: "llmwiki-1.0"
id: "RAW-UNIFIED-LOCALE-IMPLEMENTATION-20261013-001"
type: "raw"
title: "Unified Account Locale Staged Implementation"
description: "Local A, B and C implementation evidence, namespace isolation and uncompleted operational gates"
status: "archived"
source_layer: "raw"
event_type: "evidence"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "member"
  - "locale"
  - "migration"
related_docs:
  - "../decisions/ADR-0023-account-content-locale.md"
  - "../../docs/runbooks/unified-account-locale.md"
verification: "corroborated"
created_at: "2026-10-13"
updated_at: "2026-10-13"
ingested_into:
  - "../decisions/ADR-0023-account-content-locale.md"
  - "../decisions/ADR-0025-character-voice-language.md"
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
---
# Unified Account Locale Staged Implementation

## Raw Input

사용자는 승인된 2026-10-13 PRD/LLD를 읽고 서브에이전트로 병렬 구현하라고 요청했다. 원격 main은 `52d3771`로 갱신되어 이미 137 migration이 있으므로 C는 `138_drop_member_content_locale`을 사용했다. 기존 작업 파일을 보존한 별도 사본에 세 릴리스를 준비했다.

## Agent Notes

- A는 공통 매핑과 두 컬럼 원자 저장, 조건부 보정 도구를 구현했고 최신 원격 통합 후 관련 테스트 248개가 통과했다.
- B는 Member의 중복 컬럼 mapping·CHECK를 제거하고 preferred-only 조회·저장을 구현했다. 기존 API 필드와 세션 고정값은 유지했으며 관련 테스트 282개가 통과했다.
- C는 잠금·실행 시간 제한과 미이관 NULL/non-ko 거절, 현재 선택의 downgrade projection을 구현했다. 실제 disposable PostgreSQL 검증 15개에서 인증·회원·새 통화·worker 복구·seed까지 확인했다.
- 보정 CLI는 명시적 전용 URL만 사용한다. Base·회원 namespace의 불필요한 eager session import를 지연시켜 별도 CLI가 앱 비밀이나 .env를 요구하지 않도록 했다. 실제 session export는 정상 Settings 검증과 동일 객체를 유지한다. 독립 검토에서 발견한 유효 URL의 초기화 문제를 재현한 뒤 수정했다.
- 웹 18개, iOS 16개, Android 17개 호환 테스트가 통과했다. 이는 기존 앱 요청·초기 복원·경합 계약이며 실제 배포 버전이나 발행된 Hindi 음성의 증거는 아니다.

- 최종 전체 pytest는 PostgreSQL migration·async 전용 URL을 함께 명시해 3,158개가 실패·건너뛰기 없이 통과했다(462.40초, 경고 1,521개). A/B/C 독립 코드 검토에서 수정이 필요한 결함은 발견되지 않았다.

## Required Follow-up

운영자는 전체 A fleet·데이터 이관, 전체 B fleet와 B 이상 rollback 이미지를 확인한 뒤 별도 C를 적용해야 한다. 실제 Hindi 발행 콘텐츠·Voice·새 통화 수용과 운영 규모의 migration 점검은 남아 있다. 운영 DB 보정·배포·외부 발행을 이번 로컬 구현의 완료 증거로 기록하지 않는다.
