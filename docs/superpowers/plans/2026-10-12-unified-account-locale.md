# Unified Account Locale Implementation Plan

**Status:** `superseded`이며 아래 본문은 2026-10-12의 검토 이력이다. 구현 지침으로 사용하지 않는다.

**Superseded by:** [2026-10-13 Unified Account Locale Plan](2026-10-13-unified-account-locale.md)과 사용자가 승인한 `2026-10-13-prd.md`·`2026-10-13-lld.md`가 이 문서를 대체한다. 원문은 `/Users/johnhuh619/Documents/Codex/2026-10-12/new-chat/outputs/unified-account-locale/`에 있다.

두 컬럼의 영구 유지는 폐기되었다. Stage A에서만 임시로 함께 읽고 쓰며, B의 ORM/런타임 참조 제거 뒤 별도 C 릴리스에서 컬럼을 삭제한다. NULL/en·ja·hi는 비기본 선택을 보존하고 NULL/ko는 미선택 NULL을 유지한다. 아래의 NULL/ko에서 명시 한국어를 도출하는 지침은 적용하지 않는다.

보정 백업의 reverse overwrite는 수행하지 않는다. 현재 계정 선택을 유지한 schema 복원이 기본 복구다. 컬럼 삭제 뒤에는 B 이상 이미지로 복구하거나 schema downgrade를 먼저 수행한 뒤 A를 실행한다. 아래의 컬럼 삭제 제외·migration 불필요·백업 언어 자동 복원 지침은 대체되었다.

## Historical Text

아래 원문은 소스 저장소의 미커밋 문서를 복사한 이력이며, 소스 저장소 자체는 수정하지 않았다.

> **For agentic workers:** `superpowers:executing-plans`를 사용해 아래 작업을 순서대로 구현한다. 단계별 체크박스로 진행 상태를 기록한다.

**Goal:** 기존 앱과 API를 유지하면서 언어 선택 하나가 계정의 화면·새 대화·새 영상통화 언어를 함께 결정하도록 수정한다.

**Architecture:** `preferred_locale`을 계정 언어 선택으로 삼고 `content_locale`을 대응하는 호환 코드로 함께 저장한다. 공통 해석 함수를 모든 계정 언어 조회 경로에 적용하고, 기존 불일치 데이터는 조건부 보정한다. 세션에 이미 고정된 언어와 Voice는 유지한다.

**Tech Stack:** Python, FastAPI, SQLAlchemy AsyncSession, PostgreSQL, pytest이며 기존 의존성을 사용한다.

**Spec:** [Unified Account Locale Design](../specs/2026-10-12-unified-account-locale-design.md)을 먼저 읽는다.

**Status:** 구현 전 초안이다. 원격 main 갱신과 계획 작성까지 수행했으며 운영 변경은 별도 실행 단계다.

## Global Constraints

- 지원 쌍은 `ko-KR/ko`, `en-US/en`, `ja-JP/ja`, `hi-IN/hi`로 고정한다.
- `preferred_locale`과 `content_locale` 컬럼, 기존 CHECK, 기존 migration을 유지한다.
- 화면 코드만 보내는 요청과 콘텐츠 코드만 보내는 요청 및 각 응답 형태를 유지한다.
- 두 컬럼은 명시적인 UPDATE 한 번과 커밋 한 번으로 저장한다.
- 유효한 `preferred_locale`이 우선하고 NULL일 때만 기존 `content_locale`을 사용한다.
- 기존 run과 durable 통화 요청의 언어·Voice·멱등 키를 수정하지 않는다.
- 언어 조회 실패와 없는 Voice를 다른 언어로 대체하지 않는다.
- 운영 데이터 보정은 새 서버가 모든 인스턴스에 반영된 뒤 수행한다.
- commit·push·배포는 사용자 요청이 있을 때 수행한다. 아래 구현 단계 자체가 이를 승인하지 않는다.

## Review Focus

1. `preferred_locale=NULL, content_locale=en` 계정은 영어를 유지해야 한다. Task 1과 Task 3에서 검증한다.
2. `hi-IN/ko` 계정은 보정 전에도 새 대화에서 힌디어를 사용해야 한다. Task 2에서 검증한다.
3. 화면 코드만 보내는 이전 앱, 콘텐츠 코드만 보내는 게스트, 두 요청을 보내는 최신 앱이 모두 같은 쌍을 남겨야 한다. Task 1에서 검증한다.
4. 동시 PATCH와 보정 경합이 언어 쌍을 분리하거나 최신 사용자 선택을 덮어쓰지 않아야 한다. Task 1과 Task 3의 실제 PostgreSQL 테스트로 검증한다.
5. 언어 변경 후 기존 세션은 기존 값을 유지하고, 힌디어 Voice가 없는 새 통화는 기존 409를 반환해야 한다. Task 2와 Task 4에서 검증한다.

## Repository Scope

| Repository | Planned work |
|---|---|
| `api-svc` | 공통 계정 언어, 호환 저장·조회, 데이터 보정 도구와 회귀 테스트를 구현한다. |
| `frontend` | 기존 요청 형식과 계정 복원을 검증한다. 제품 코드 변경을 전제로 하지 않는다. |
| `relationship-quest-chat` | 기존 `locale=hi` 세션과 콘텐츠 제공 상태를 확인한다. 프로토콜을 변경하지 않는다. |
| `backoffice` / `voice-svc` | 기존 절차로 대상 환경의 힌디어 Voice 발행과 매핑을 확인한다. API 코드를 추가하지 않는다. |
| `deployments` / `.env` | 전환 환경과 배포 대상 확인에 사용한다. 이번 계획에서 설정 변경을 요구하지 않는다. |

## Task 1: Atomic Account Preference Writes

**Files:**

- Create: `app/models/member/account_locale.py`, `tests/services/test_account_locale.py`, `tests/integration/test_account_locale_postgres.py`를 추가한다.
- Modify: `app/services/member/preferences.py`, `app/services/member/profile.py`, `app/api/routes/members.py`, `app/models/member/ui_locale.py`, `app/models/member/member.py`의 계정 언어 처리와 설명을 수정한다.
- Test: `tests/routes/test_member_preferences.py`를 수정한다. `app/api/schemas/member.py`의 요청·응답 형태는 유지한다.

**Interfaces:**

- `AccountLocale(preferred_locale: str, content_locale: ContentLocale)`은 frozen dataclass로 정의한다.
- `account_locale_from_ui(preferred_locale: str) -> AccountLocale`과 `account_locale_from_content(content_locale: ContentLocale) -> AccountLocale`은 네 쌍만 허용한다.
- `resolve_account_locale(*, preferred_locale: str | None, content_locale: ContentLocale) -> AccountLocale`은 명시된 계정 언어를 우선한다. 잘못된 값은 `ValueError`로 거절한다.
- `read_account_locale(db: AsyncSession, member_id: int) -> AccountLocale | None`은 두 컬럼을 같은 SELECT로 읽는다. 회원 부재는 None, 조회 오류는 전파한다.
- `update_account_locale(db: AsyncSession, member_id: int, *, locale: AccountLocale) -> Member | None`은 두 컬럼을 같은 UPDATE에 포함하고 기존 서비스와 같이 커밋한다.
- 기존 `update_content_locale`과 `update_preferred_locale`의 인자·반환형은 유지하고 공통 저장 함수로 위임한다.

- [ ] **Step 1: Add failing mapping and compatibility tests.** 네 쌍의 양방향 변환, `hi-IN/ko → hi-IN/hi`, `NULL/en → en-US/en`, 잘못된 값의 거절을 단위 테스트로 추가한다. 기존 `test_ui_and_content_preferences_are_independent`와 `test_hindi_ui_preference_persists_independently_of_content_language`를 새 규칙의 테스트로 명시적으로 교체한다. 이전 앱의 UI-only PATCH 후 GET이 `hi-IN/hi`인지, content-only `en` PATCH 후 GET이 `en-US/en`인지, 최신 앱의 `content_locale=hi` 다음 `preferred_locale=hi-IN` 요청이 같은 쌍을 남기는지 확인한다. 인증·계정 격리·422·프로필 수정·소셜 로그인 보존 테스트는 유지한다.
- [ ] **Step 2: Confirm failures.** `uv run pytest tests/services/test_account_locale.py tests/routes/test_member_preferences.py -q`를 실행하고 새 규칙의 assertion 실패를 확인한다.
- [ ] **Step 3: Implement the shared value and write service.** 위 인터페이스와 명시적인 두 컬럼 UPDATE를 구현한다. ORM identity map에 기존 Member가 있는 경우도 반환값을 최신화한다. `GET /members/me`와 프로필 수정 응답은 메모리에서 공통 해석 함수를 적용하며 읽기 자체로 저장하지 않는다. 기존 PATCH 응답은 받은 요청의 형식을 유지한다.
- [ ] **Step 4: Add PostgreSQL concurrency tests.** disposable DB와 두 AsyncSession을 사용한다. 두 요청이 같은 이전 행을 읽었고 각각 한 컬럼의 기존 값과 선택값이 같아도, 커밋 결과가 네 유효한 쌍 중 하나임을 확인한다. 중간 오류로 두 컬럼이 부분 저장되지 않는지 확인한다. 기기나 입력 언어에 의존하는 코드를 추가하지 않는다.
- [ ] **Step 5: Verify the task.** Step 2의 명령과 새 PostgreSQL 테스트를 실행한다. 응답 구조·상태 코드·두 CHECK가 유지되고 테스트가 통과해야 한다. PostgreSQL 설정은 기존 `tests/integration/test_call_session_postgres.py`와 CI의 disposable DB 패턴을 따른다.

## Task 2: Shared Reads and Session Pinning

**Files:**

- Modify: `app/api/content_locale.py`, `app/services/character/voice_lookup.py`, `app/services/character/chat_svc.py`를 수정한다.
- Test: `tests/services/test_voice_lookup.py`, `tests/test_chat_svc_locale.py`, `tests/services/test_call_session.py`, `tests/test_resumable_call_contract.py`, `tests/routes/test_explore.py`, `tests/routes/test_character_profile.py`, `tests/test_character_profile_card.py`를 검증한다.
- Reference: `app/services/conversation/call_session.py`의 durable 요청은 변경하지 않는다.

**Interfaces:** Task 1의 `read_account_locale`을 사용한다. 기존 `resolve_content_locale(db, locale, member_id)`, `resolve_call_voice(db, *, member_id, character_id)`, `_content_locale_for(member_id)`의 인터페이스를 유지한다.

- [ ] **Step 1: Add failing read-path regressions.** 보정하지 않은 `hi-IN/ko` 행을 직접 준비한다. 명시적 쿼리가 없는 프로필·탐색은 `hi`를, 새 일반 대화 요청은 `locale=hi`를 사용해야 한다. `hi` Voice가 있을 때 새 통화의 `session_request`와 chat-svc 요청에 `locale=hi` 및 해당 Voice UUID가 함께 있어야 한다. Voice가 없으면 409의 `detail.locale=hi`이고 한국어 생성 요청이 없어야 한다.
- [ ] **Step 2: Confirm failures.** `uv run pytest tests/services/test_voice_lookup.py tests/test_chat_svc_locale.py tests/routes/test_explore.py tests/routes/test_character_profile.py -q`로 불일치 행의 새 기대값이 실패하는지 확인한다.
- [ ] **Step 3: Replace account locale reads.** 두 컬럼을 함께 해석하는 공통 조회를 사용한다. `_content_locale_for`의 짧은 DB 세션과 외부 HTTP 이전 반환을 유지한다. 프로필·탐색의 명시적 쿼리 언어 우선순위와 비회원 한국어 기본값은 유지한다. 통화와 일반 대화는 회원 부재·조회 실패를 한국어로 덮지 않는다.
- [ ] **Step 4: Extend recovery regressions.** 한국어로 고정된 기존 run과 durable 요청을 만든 뒤 계정만 힌디어로 변경한다. 재사용·응답 유실 복구가 기존 `locale`, `voiceId`, 멱등 키를 유지하는지 확인한다. 새 run만 힌디어가 되는지, 명시적 프로필 쿼리가 계정 설정을 바꾸지 않는지도 확인한다.
- [ ] **Step 5: Verify the task.** 위 Test 목록을 한 번에 실행한다. 기존 재개·정산·오류 계약과 한국어·영어·일본어 회귀가 통과해야 한다. 계정 언어를 직접 읽는 나머지 호출부를 검색해 남은 경로의 사용 목적을 확인한다.

## Task 3: Conditional Data Reconciliation and Documentation

**Files:**

- Create: `app/services/member/locale_reconciliation.py`, `scripts/reconcile_member_locales.py`, `tests/services/test_member_locale_reconciliation.py`, `docs/runbooks/unified-account-locale.md`를 추가한다.
- Test: `tests/integration/test_account_locale_postgres.py`에 보정 경합 검증을 추가한다.
- Modify: 구현이 끝난 후 `llmwiki/decisions/ADR-0023-account-content-locale.md`, `ADR-0025-character-voice-language.md`, `ADR-0029-character-profile-card-and-content-locale.md`와 관련 인덱스·raw·log를 실제 계약에 맞춘다.

**Interfaces:**

- `LocaleRepair(member_id: int, before_preferred_locale: str | None, before_content_locale: ContentLocale, after: AccountLocale)`은 보정 한 행의 기록이다.
- `plan_locale_repair(member_id: int, *, preferred_locale: str | None, content_locale: ContentLocale) -> LocaleRepair | None`은 Task 1의 해석 규칙을 사용하고 일치하는 행은 None을 반환한다.
- `apply_locale_repair(db: AsyncSession, repair: LocaleRepair) -> bool`은 변경 전 두 값이 현재 DB와 같을 때만 두 값을 갱신한다. 커밋은 배치 실행자가 관리한다.
- 스크립트는 기본 dry-run, 명시적 `--environment`, 선택적 `--apply --expected-count N --backup-file PATH`를 제공한다. DB 연결값은 저장소의 기존 설정을 읽고 출력하지 않는다.

- [ ] **Step 1: Add failing repair tests.** `hi-IN/ko`, `NULL/en`, 이미 일치하는 `ja-JP/ja`를 준비해 앞의 두 행만 계획되는지 확인한다. NULL 비교, 재실행 무변경, 예상 건수 불일치 시 적용 거절, 실패 시 배치 롤백을 검사한다. 후보 조회 후 사용자가 언어를 변경하면 보정이 그 행을 건너뛰는 PostgreSQL 테스트를 추가한다.
- [ ] **Step 2: Confirm failures.** `uv run pytest tests/services/test_member_locale_reconciliation.py tests/integration/test_account_locale_postgres.py -q`를 실행하여 새 도구가 없는 상태의 실패를 확인한다.
- [ ] **Step 3: Implement dry-run and guarded apply.** 공통 변환을 재사용하고 NULL-safe 비교 조건으로 갱신한다. 대상 환경·점검 건수·적용·건너뜀을 보고한다. 백업에는 회원 ID와 전후 언어 쌍만 저장하고 파일 권한은 0600으로 제한한다. 확인용 출력에도 개인정보·연결 문자열은 포함하지 않는다. 복원 절차는 현재 값이 보정 결과와 같은 행에만 변경 전 값을 적용한다.
- [ ] **Step 4: Verify on disposable PostgreSQL.** Step 2의 테스트를 통과시킨 뒤 샘플 데이터에서 dry-run → apply → 재점검 순서로 실행한다. 재점검 대상이 0이며 동시 사용자 변경과 기존 세션이 보존되어야 한다.
- [ ] **Step 5: Record the final contract.** 위 ADR들과 운영 안내를 갱신한다. 독립 UI·콘텐츠 설정에서 단일 계정 언어로 바뀐 이유, NULL 처리, 기존 세션 유지, Voice 필요 조건과 롤백을 기록한다. 관련 raw를 실제 합성 후에만 ingested로 바꾼다.

## Task 4: Compatibility, Hindi Readiness, and Rollout

**Files:** Task 3의 운영 안내에 결과를 기록한다. 기존 frontend의 `WEB/src/api/memberApi.test.js`, `IOS/dokilabsTests/MemberLocaleTests.swift`, `IOS/dokilabsTests/LocalePreferenceRaceTests.swift`, `AND/app/src/test/java/com/dokilabs/android/network/MemberLocaleTest.kt`와 각 플랫폼의 언어 저장 코드를 참고한다. backoffice의 `docs/runbooks/hindi-locale.md`와 `voice-svc/docs/HINDI-READINESS.md`를 사용한다.

- [ ] **Step 1: Verify the existing clients.** frontend의 WEB 디렉터리에서 `node --test src/api/memberApi.test.js`를 실행한다. 웹·iOS·Android의 기존 요청 필드와 `GET /members/me` 복원 동작을 확인한다. 서버 호환 테스트에서 이전 UI-only 요청, 게스트 content-only 요청, 최신 두 요청 흐름을 모두 검증한다. 실제 기기가 필요하면 대상 앱 버전을 기록하고 환경에서 확인한다.
- [ ] **Step 2: Run the final server gates.** 새 회귀 테스트와 기존 전체 `uv run pytest -q`를 CI와 같은 disposable PostgreSQL 설정으로 실행한다. `python scripts/llmwiki validate`, `python scripts/sync-agent-skills --check`, `git diff --check`도 통과해야 한다. skip된 PostgreSQL 검증을 통과로 기록하지 않는다.
- [ ] **Step 3: Prepare Hindi Voice before acceptance.** 대상 환경의 활성 캐릭터에 `hi` 콘텐츠가 제공되는지 확인한다. 기존 backoffice 절차로 힌디어 Voice의 실제 발행 상태와 재생을 검증하고 `character_voice_language.language=hi`에 해당 UUID를 연결한다. 임시 UUID만 등록한 상태를 준비 완료로 판단하지 않는다. 누락한 캐릭터는 409 검증 결과와 함께 남긴다.
- [ ] **Step 4: Deploy the compatible API and reconcile data.** 운영 반영이 요청된 단계에서 모든 인스턴스에 새 서버를 배포한다. dry-run 결과와 예상 건수를 확인하고 조건부 보정을 적용한다. 원격 main 갱신과 실제 서비스 배포를 혼동하지 않는다.
- [ ] **Step 5: Verify the reported scenario.** 기존 앱에서 힌디어를 선택하고 새 영상통화를 시작한다. 계정 응답이 `hi-IN/hi`, 새 durable 요청과 chat-svc 세션이 `locale=hi`, Voice가 힌디어인지 확인한다. 영상통화 중 보낸 채팅에 힌디어 응답이 오는지 실제로 확인한다. 한국어 기존 세션 복구와 네 언어 전환도 확인한다.

## Completion Criteria

서버 코드·회귀 테스트·보정 도구·문서 검증이 통과하면 구현을 완료한 것으로 본다. 보고된 영상통화 문제의 최종 해결은 대상 환경의 발행된 힌디어 Voice와 실제 새 통화 검증까지 통과했을 때 선언한다. 앱 업데이트를 필수 조건으로 삼지 않는다.

## Planning Verification

2026-10-12 원격 main 갱신 후 기존 `test_member_preferences.py`, `test_voice_lookup.py`, `test_chat_svc_locale.py`의 50개 테스트가 통과했다. 이는 현재 구현의 기준 확인이며 위에 계획한 새 동작이 이미 구현되었다는 의미는 아니다. 검토 초점 다섯 가지를 각 Task의 테스트에 배정했고, 읽기·쓰기·보정 인터페이스의 이름과 타입을 맞췄다.
