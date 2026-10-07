---
schema_version: "llmwiki-1.0"
id: "RAW-HINDI-LOCALE-20261007-001"
type: "raw"
title: "Hindi account and UI preferences with pinned session Voice"
description: "User request to add hi content and hi-IN UI preferences while preserving per-language Voice rejection, pinned session recovery, and immutable migration history"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "member"
  - "locale"
  - "voice-svc"
related_docs:
  - "../decisions/ADR-0023-account-content-locale.md"
  - "../decisions/ADR-0025-character-voice-language.md"
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
verification: "corroborated"
created_at: "2026-10-07"
updated_at: "2026-10-07"
ingested_into:
  - "../decisions/ADR-0023-account-content-locale.md"
  - "../decisions/ADR-0025-character-voice-language.md"
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
---
# Hindi account and UI preferences with pinned session Voice

## Raw Input

- 사용자의 직접 요청은 “인도에서 주로 쓰는 언어 힌디어 버전도 서비스에 추가하자. 추가하기 전 연관된 모든 프로젝트를 원격의 main으로 갱신하자”였다.
- 구현에서는 기존 `hi-IN` 화면 지원에 계정·콘텐츠 언어 `hi`를 연결하고, 새 migration과 언어별 Voice·복구 계약을 검증했다. 이는 상위 요청을 수행하기 위해 선택한 작업 범위다.
- 프로필·인트로 정본에 한국어만 있어 소개 화면에도 힌디어를 제공하도록 카드 7개와 인트로 21세트를 추가 저작했다. 기존 한국어·식별자·문화 설정은 보존했다.
- 저장소 지침에 따라 기존 migration과 사용자 작업을 보존하고 commit·push는 수행하지 않았다. 이번 구현은 로컬 변경과 disposable PostgreSQL 검증으로 진행했으며 배포·운영 적재는 수행하지 않았다. 테스트 연결정보와 DSN은 공개하지 않았다.

## Agent Notes

최신 `origin/main`은 `be66f13d4c6fa0568c560c712c35a8c52326995d`였다. 처음 작업한 `89f8383`보다 57 commit 앞서 있어 변경을 stash로 보존하고 fast-forward한 뒤 통합했다. 최신 main에는 UI 언어 `hi-IN`, migration 114, 공용 언어 목록을 쓰는 통화 요청 검증이 이미 있었으므로 중복 구현을 제거했다. main의 기존 migration은 모두 보존하고 head 124 다음에 `125_content_locale_hi`를 추가했다.

남은 구현 누락은 `ContentLocale`, `SUPPORTED_CONTENT_LOCALES`와 회원·프로필 카드·인트로 패널의 콘텐츠 언어 CHECK였다. 공용 콘텐츠 언어 목록을 확장하면 회원 API, 프로필 쿼리와 콘텐츠 적재 검증, 세션 생성과 복구가 같은 `hi` 값을 받는다. 설정 기본값, 기존 통화 요청 형식, 저작 콘텐츠의 한국어 폴백은 보존한다. 125 downgrade는 힌디어 설정이나 저작 콘텐츠가 남아 있으면 거절하고, 이전 main에서도 유효한 UI 설정 `hi-IN`은 유지한다.

`docs/erd.html`은 콘텐츠 언어 추가를 migration 062로 표기했으나 실제 revision과 ADR-0023은 089다. ADR-0023의 UI 지원 절은 실제 114를 103으로 표기했다. 현재 migration 파일과 최신 main 이력을 근거로 회원 콘텐츠 언어 089, UI 언어 114, 콘텐츠 확장 125로 정정했다.

프로필 카드와 인트로는 `deploy/roles.yaml`의 잡과 `scripts/load_stage_intro_panels.py`가 저장소 묶음을 정본으로 사용한다. 백오피스 DB 정본 전환은 아직 `docs/tech-debt.md` S1의 미착수 항목이다. 초기 서버 검증 당시 두 묶음에는 한국어 카드 7개와 인트로 21세트만 있었으므로 추가 저작이 필요함을 보고했다. 이후 사용자의 추가 저작 요청을 아래 결과에 반영했다. ADR-0029의 기존 “실제로 고른 언어” 표현은 응답의 `content_locale: hi`와 한국어 폴백이 함께 존재하는 코드·테스트를 충분히 설명하지 않아 선택한 언어 축으로 명확히 했다.

## Verification

최신 main으로 통합한 뒤 구현 전 회귀 테스트의 실패를 먼저 확인했다. 다음 전체·PostgreSQL 결과는 서버 언어 허용 변경의 검증 기록이며, 후속 힌디어 자료 저작에 전체 pytest를 다시 실행하지 않았다. 전용 PostgreSQL 16.15에서 `.env`를 비활성화하고 연결정보를 테스트 하위 프로세스 환경변수로만 전달해 전체 pytest를 실행했다. 결과는 2,772건 통과이며 실제 PostgreSQL을 사용하는 케이스는 migration 126건과 integration 84건, 총 210건이다. integration 집계에는 DB 용량·시간 제한 검사 9건이 포함된다.

집중 검증은 19건 통과이며 실제 PostgreSQL 케이스는 18건이다. migration 125의 여섯 케이스가 124의 기존 회원·카드·패널 행 보존, `hi` 신규 입력, 잘못된 언어와 중복 입력 거절을 검증했다. 회원과 카드·패널에 각각 힌디어 행을 남긴 네 rollback 시도는 revision과 행을 보존하면서 거절됐다. 힌디어 콘텐츠가 없는 rollback은 기존 `hi-IN` UI 설정을 보존하고 `hi` 입력을 다시 거절했으며, 125 재적용도 통과했다.

통화 세션 PostgreSQL 검증 9건에는 힌디어 신규 세션의 언어와 Voice 전달, `ko/en/ja/hi` 각각의 프로세스 종료 후 복구가 포함된다. 계정 언어와 Voice 매핑을 바꾼 뒤에도 기존 요청의 언어·UUID·멱등 키가 유지됐다. 연결정보 파일과 DSN은 출력하지 않았으며 API가 생성한 `rqc_test_api_*` DB는 모두 정리되어 남은 이름이 없다. 부모가 준비한 공용 테스트 서버는 유지했다.

`python scripts/llmwiki validate`와 `python scripts/sync-agent-skills --check`가 통과했다. 문서 검증에는 source freshness 경고 9건이 있다. `git diff --check`도 통과했고 Alembic의 단일 head는 `125_content_locale_hi`다. 원본 stash는 보존하며 commit·push·deploy·서비스 DB migration은 실행하지 않았다.

## Authored Hindi Content

`data/character_profile_cards.json`의 한국어 카드 7개 뒤에 `locale: hi` 카드 7개를, `data/approved_stage_stories.json`의 한국어 인트로 21세트 뒤에 힌디어 21세트를 추가했다. 힌디어 패널은 243개이며, 전체 로더 입력은 카드 14개·인트로 42세트·패널 486개다. 원문에 한글이 있는 576개 필드를 데바나가리 힌디어로 옮겼으며, 한국어 카드에서 비어 있던 이름·자기소개·직업·취미·취향·한 줄 소개·구형 TMI도 기존 seed와 등록 migration을 기준으로 채워 프로필의 한국어 폴백을 없앴다.

`yoon-chaerin`은 migration 112의 현행 이름 남규리를 번역한 `नाम ग्युरी`로 표시한다. handle과 캐릭터·단계 식별자는 보존한다. 한국 음식·한강·홍대·야구장·팬사인회 등의 배경을 유지하고 여성 화자의 동사와 원문의 존댓말·반말 전환을 반영했다. `height`·MBTI·TMI 공개 단계·선택지 id·패널 타입·사진 URL·연출 시간·순서·사진 대기 설정은 원문과 같다.

한국어 두 묶음의 기존 레코드 구간은 최신 main의 바이트와 같고, 기존 레코드의 모든 값도 같다. 새로운 언어 항목을 연결하기 위한 배열 구분자와 바깥 닫는 구간 외에 원문을 다시 포맷하지 않았다. 모든 힌디어 카드의 문자열 길이 제약과 두 로더의 자료 검증을 통과했다.

실제 묶음을 적재한 뒤 `GET locale=hi`를 호출하는 신규 테스트 두 건은 추가 저작 전에 한국어 이름·패널 본문 때문에 실패했고, 추가 후 통과했다. 같은 로더로 두 번 적재해 언어별 카드 중복이 생기지 않는지, TMI 잠금이 유지되는지, 단계 UID가 같은지, 일곱 프로필의 번역 가능한 필드와 21단계의 패널·표지·선택지·응답·도착 문구에 한국어 폴백이 없는지 확인했다. 최종 문구 수정 후 프로필·인트로 관련 회귀 51건이 통과했다. 대상은 `test_hindi_authored_content.py`, `test_character_profile_card.py`, `test_interactive_stage_stories.py`, `test_stage_intro_panel_contract.py`, `routes/test_character_profile.py`다. 전체 pytest와 PostgreSQL은 이 추가 저작에서 반복하지 않았다.

문서 검증과 스킬 동기화 검사가 다시 통과했고 문서 source freshness 경고는 기존 9건이다. `git diff --check`도 통과했다. 원격 main을 다시 조회한 결과 tip은 통합 기준과 같은 `be66f13d4c6fa0568c560c712c35a8c52326995d`였으며 기존 migration과 원본 stash를 보존했다.

이번 추가 범위는 두 JSON의 저작과 계약 검증이다. 기존 API의 `stages[].story`와 `stages[].label`은 언어 컬럼이 없는 legacy 단계 값이므로 한국어를 유지한다. 힌디어 본문은 `intro_panels`로 제공되며, 힌디어 JSON의 `intro_story`로 한국어 legacy 컬럼을 덮어쓰지 않는다. 성별 enum도 그대로다. 서비스 DB에 자료를 적재하거나 캐릭터 활성화·운영 promotion을 실행하지 않았다.

## Changed Paths

이 작업에서 변경한 저장소 경로는 다음 35개다. 기존 migration 파일은 수정하지 않았으며, 후속 저작 요청에 따라 두 콘텐츠 정본에 힌디어 레코드만 추가했다.

```text
alembic/versions/125_content_locale_hi.py
app/api/schemas/character.py
app/models/character/character_profile_card.py
app/models/character/character_stage_intro_panel.py
app/models/member/content_locale.py
app/models/member/member.py
app/models/member/ui_locale.py
data/approved_stage_stories.json
data/character_profile_cards.json
docs/api-spec.html
docs/erd.html
docs/schema.sql
llmwiki/decisions/ADR-0023-account-content-locale.md
llmwiki/decisions/ADR-0025-character-voice-language.md
llmwiki/decisions/ADR-0029-character-profile-card-and-content-locale.md
llmwiki/decisions/index.md
llmwiki/index.md
llmwiki/log.md
llmwiki/raw/2026-10-07-hindi-locale.md
llmwiki/raw/index.md
scripts/load_stage_intro_panels.py
tests/integration/test_call_finalization_postgres.py
tests/integration/test_call_session_postgres.py
tests/migrations/conftest.py
tests/migrations/test_chat_stream_attempt_migration.py
tests/migrations/test_clean_rollout_chain.py
tests/migrations/test_member_content_locale_hi_migration.py
tests/routes/test_conversations_api.py
tests/routes/test_member_preferences.py
tests/services/test_call_session.py
tests/services/test_voice_lookup.py
tests/test_character_profile_card.py
tests/test_chat_svc_locale.py
tests/test_hindi_authored_content.py
tests/test_interactive_stage_stories.py
```

## Required Follow-up

적용 시에는 migration 125 이후 배포 잡으로 새 묶음을 적재해야 한다. 같은 작업에서 chat-svc의 기존 다섯 캐릭터 힌디어 팩을 준비했고 기존 UID를 보존했다. 발행된 힌디어 Voice UUID는 각 캐릭터 음성 묶음의 `hi` 행에 등록해야 한다. 테스트용 Voice UUID와 임시 PostgreSQL은 운영 매핑을 대신하지 않는다.

## Rollout Verification

2026-10-08 사용자 요청에 따라 원격 main에 변경을 올리고 현재 dev RDS에 migration 125를
적용했다. 기존 loader로 힌디어 카드 7개와 패널 243개를 적재하고 실제 DB의 locale별 행 수를
조회했다. 한국어 카드와 패널도 각각 7개·243개다. 실제 힌디어 Voice 매핑은 아직 없다.

첫 main CI에서는 현행 번들을 migration 109에 적재하던 PostgreSQL 회귀가 실패했다.
최신 번들에 추가한 hi 행에는 migration 125의 제약이 필요하다. 이 테스트는 캐릭터 등록 뒤
현재 head까지 migrate하고 loader를 실행하도록 맞췄다. 기존 한국어 검증을 유지하며 힌디어
본문, 모든 언어의 단계·프로필, 두 번 적재한 전체 행 수의 일치를 확인한다. 이후 migration으로
등록된 다른 캐릭터도 정상 적재되므로 전체 카드 수를 1개로 가정하지 않는다.

실패를 전용 disposable PostgreSQL에서 재현한 뒤, 해당 migration 모듈과 힌디어 migration·
실제 저작 번들 HTTP 회귀를 다시 실행해 15개가 통과했다. 이 검증에는 RDS를 fixture로 연결하지
않았다. 키값과 DB 접속 정보는 이 기록에 포함하지 않는다.
