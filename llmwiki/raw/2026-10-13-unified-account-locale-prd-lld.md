---
schema_version: "llmwiki-1.0"
id: "RAW-UNIFIED-ACCOUNT-LOCALE-20261013-001"
type: "raw"
title: "Unified Account Locale PRD and Staged Column Removal"
description: "User authorizes preferred-locale-only final storage, temporary Stage A compatibility, separate B/C releases, preserved unset accounts and sessions, and guarded reconciliation and rollback"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "member"
  - "locale"
  - "migration"
  - "compatibility"
related_docs:
  - "../decisions/ADR-0023-account-content-locale.md"
  - "../decisions/ADR-0025-character-voice-language.md"
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
  - "../../docs/runbooks/unified-account-locale.md"
  - "../../docs/superpowers/plans/2026-10-13-unified-account-locale.md"
  - "2026-10-12-unified-account-locale-plan.md"
verification: "corroborated"
created_at: "2026-10-13"
updated_at: "2026-10-13"
ingested_into:
  - "../decisions/ADR-0023-account-content-locale.md"
  - "../decisions/ADR-0025-character-voice-language.md"
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
---
# Unified Account Locale PRD and Staged Column Removal

## Raw Input

사용자는 2026-10-13 PRD/LLD에 따라 계정 언어를 통합하도록 승인했다. 원문은 `/Users/johnhuh619/Documents/Codex/2026-10-12/new-chat/outputs/unified-account-locale/2026-10-13-prd.md`와 같은 디렉터리의 `2026-10-13-lld.md`다. 두 문서는 2026-10-12의 두 컬럼 영구 유지 계획을 명시적으로 대체한다. 최종 회원 저장은 nullable `preferred_locale` 하나이며 `content_locale` API 필드는 호환을 위해 계산해 반환한다.

지원 쌍은 `ko-KR/ko`, `en-US/en`, `ja-JP/ja`, `hi-IN/hi`다. 명시적인 preferred locale을 우선하며 NULL/en·ja·hi는 비기본 콘텐츠 선택을 보존한다. NULL/ko와 신규 회원·게스트는 미선택 NULL을 유지하고 서버 콘텐츠 기본값만 `ko`다. 초기 기기 언어는 기존 앱 PATCH로 저장하며 서버가 추론하지 않는다.

Stage A는 같은 행의 두 컬럼을 읽고 두 컬럼을 명시적인 UPDATE 한 번으로 함께 저장한다. 보정은 전체 A writer 교체 뒤 예상 수 대조·0600 백업·디스크 반영·조건부 배치 UPDATE로 수행한다. Stage B는 회원 ORM과 실제 읽기·쓰기를 preferred-only로 바꾸되 DROP revision을 포함하지 않는다. Stage C는 B 전체 fleet와 자동 rollback 이미지의 실제 digest를 확인한 뒤 별도 migration 배포로 컬럼을 제거한다. migration이 서비스 교체보다 먼저 실행되는 현재 배포 순서를 고려한 결정이다.

기존 한 필드 요청·응답·422와 GET의 두 언어 필드를 유지한다. 새 세션은 한 계정 언어로 Voice와 locale를 함께 고정한다. 이미 시작한 run·durable 통화 요청·멱등 키는 유지하며, 계정 DB 오류·Voice/콘텐츠 미제공을 한국어로 대체하지 않는다. 공개 profile/explore의 명시 query와 기존 번역 누락 폴백도 유지한다.

DROP 뒤 서비스 복구는 B 이상 이미지 또는 schema downgrade 뒤 A 실행 순서다. downgrade는 현재 preferred locale에서 콘텐츠 값을 projection하며 과거 백업 preferred 값을 자동 reverse overwrite하지 않는다. 선택 버전이 없어 값 비교만으로 사용자의 중간 재선택을 알 수 없다는 이유다.

## Agent Notes

ADR-0023의 독립 UI/콘텐츠 설정, ADR-0025의 독립 콘텐츠 컬럼 입력, ADR-0029의 화면 언어와 다른 계정 축은 새 제품 결정으로 대체되었다. 새 raw를 세 ADR의 source_refs로 연결하고 각 문서에서 변경 범위·Stage A·최종 B/C를 명시한다. Voice 묶음/UUID·저작 콘텐츠 언어별 행·세션 pin·약관 언어는 대체 대상이 아니다.

소스 저장소 `/Users/johnhuh619/projects/api-svc`의 미커밋 2026-10-12 plan/spec/raw와 기존 raw index/log 변경을 공유 clone으로 먼저 복사했다. 소스 저장소는 수정하지 않았으며 과거 raw·maintenance entry는 원문으로 보존했다. 과거 계획은 superseded 배너 아래 이력으로 남긴다. 2026-10-12 raw의 pending 상태는 과거 제안에 대한 상태이며 이번에 승인된 새 결정의 합성 상태와 구분한다.

Backoffice Member mirror는 두 locale 컬럼을 매핑하지 않는다. 플랫폼 metadata 정렬 테스트의 비교 표 목록에도 Member가 없어 locale 삭제 안전성의 증거가 아니다. `scripts/seed.py`의 실제 schema 반사와 `scripts/localdb.py`의 ORM 기반 생성, 배포 API 자식 worker·batch·admin·seed·예약/수동 job을 runbook inventory에 기록한다. 이 조사에서 외부 저장소나 HTML/schema.sql을 수정하지 않는다.

PRD/LLD의 초기 기준 commit은 `84630fe5e92aa215f5904c59aa21458ef18615bb`다. 이후 사용자는 remote main `52d377134ac0071995444aad53a5f679e4a83e7b`를 별도 통합 비교 기준으로 알렸다. 해당 FETCH_HEAD의 기존 migration `137_media_app_hidden`이 `136_device_morning_call_alarms`를 잇는 것을 읽기만 확인했다. 통합 A/B의 head는 137이며 C 예정 revision은 `138_drop_member_content_locale`, down_revision은 `137_media_app_hidden`이다. 초기 조사 근거를 최신 원격 상태나 통합 완료 증거로 바꾸지 않는다. 실제 checkout과 integrated test 기준은 부모 담당자가 확정한다.

이번 합성은 사용자가 승인한 의도·전환 제약의 기록이다. 로컬 Stage A 구현과 운영 배포를 구분하며 B/C 실행, 운영 digest·보정, PostgreSQL 통과, 실제 Hindi 발행·통화 성공을 주장하지 않는다. 테스트 전용 DB 준비는 통과 증거가 아니다.

## Required Follow-up

- 부모 담당자는 통합 코드·실제 disposable PostgreSQL 검증과 Stage A snapshot을 확인해야 한다.
- 운영자는 전체 A fleet 이후 데이터 이관하고 B 전체 runtime·실제 digest·rollback gate를 확인한 뒤 별도 C를 실행해야 한다.
- C 담당자는 HTML/DDL의 저장 컬럼과 API 호환 필드를 구분해 갱신하고 실제 upgrade/downgrade를 검증해야 한다.
- Hindi 운영 담당자는 발행 콘텐츠·실제 Hindi Voice·캐릭터 매핑과 새 영상통화의 채팅·음성을 확인해야 한다. 구조 전환 완료와 Hindi 서비스 완료는 따로 기록해야 한다.
