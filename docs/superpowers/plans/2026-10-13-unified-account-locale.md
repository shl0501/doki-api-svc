# Unified Account Locale Staged Implementation Plan

**Date:** 2026-10-13이며 Asia/Seoul을 기준으로 한다.

**Status:** A/B/C를 각각 별도 로컬 릴리스로 구현했다. 운영 배포·데이터 보정·운영 컬럼 삭제·실제 힌디어 수용은 미수행이다.

**Authority:** 사용자가 승인한 `2026-10-13-prd.md`와 `2026-10-13-lld.md`를 따른다. 원문 경로는 `/Users/johnhuh619/Documents/Codex/2026-10-12/new-chat/outputs/unified-account-locale/`다.

**Supersedes:** [2026-10-12 plan](2026-10-12-unified-account-locale.md)과 [2026-10-12 spec](../specs/2026-10-12-unified-account-locale-design.md)의 두 컬럼 영구 유지·NULL 기본 선택 확정·역방향 데이터 복원 지침을 대체한다. 과거 문서와 raw는 이력으로 보존한다.

**Runbook:** [Unified Account Locale Runbook](../../runbooks/unified-account-locale.md)에 환경별 gate·fleet digest·보정·복구·남은 수용 증거를 기록한다.

## Scope and Coordination

공유 작업 clone에서 각 담당자는 배정된 서로 겹치지 않는 파일만 수정한다. 다른 담당자의 변경을 되돌리지 않고 commit·switch·stage·push를 수행하지 않는다. 운영 DB 접근·배포·외부 발행 없이 기존 `.venv/bin/python -m pytest`로 검증한다. 테스트에 application DB 환경을 사용하지 않고 명시적으로 제공된 disposable PostgreSQL만 사용한다.

부모 담당자는 계정 변환·preferences/profile writer·Member·member route와 해당 테스트를 맡는다. 언어 조회 담당자는 profile/explore resolver·새 chat/Voice 경로와 해당 회귀를 맡는다. 보정 담당자는 조건부 계획·CLI·원자 저장/보정 경합 테스트를 맡는다. 문서 담당자는 이 계획·runbook·ADR-0023/0025/0029·raw/index/log·대체된 2026-10-12 문서를 맡는다. HTML과 `docs/schema.sql`의 최종 변경은 C 담당자에게 남긴다.

## Invariants

- 계정 언어의 최종 저장 값은 nullable `member.preferred_locale` 하나다. 지원 쌍은 `ko-KR/ko`, `en-US/en`, `ja-JP/ja`, `hi-IN/hi`이며 명시적 매핑으로 변환한다.
- A는 같은 행의 두 컬럼을 읽고 두 컬럼을 명시적 UPDATE 한 번으로 함께 저장한다. B는 ORM mapping까지 제거해 preferred locale만 읽고 쓴다. C는 별도 migration으로 컬럼과 콘텐츠 CHECK를 제거한다.
- 명시적 preferred locale을 우선하고 NULL/en·ja·hi는 비기본 선택을 보존한다. NULL/ko와 신규 회원·게스트는 NULL을 유지한다. `content_locale_for(None)`은 `ko`다.
- 한 필드 PATCH·기존 응답 형태·GET의 두 언어 필드·401/404/422를 유지한다. 일반 프로필·소셜 로그인·명시 query 조회는 계정 언어를 초기화하거나 저장하지 않는다.
- 마지막 커밋의 완전한 계정 선택을 유지한다. 데이터 보정은 후보 당시 두 값이 아직 같은 행만 갱신하고 GET으로 보정하지 않는다.
- 새 세션 locale와 Voice는 같은 결정으로 고정한다. 기존 run·durable 요청·멱등 키는 유지하며 DB 오류·언어 제공 불가를 한국어로 숨기지 않는다.
- A/B 이미지에 DROP revision을 포함하지 않는다. `deploy/roles.yaml`의 migration 선실행 때문에 B 전체 교체와 C DROP은 같은 배포로 합치지 않는다.
- 백업 언어의 reverse overwrite는 수행하지 않는다. DROP 이후 복구는 B 이상 이미지 또는 현재 preferred locale로 projection한 schema downgrade 뒤 A 실행 순서다.

## Stage A: Compatibility Implementation

- [x] 순수 변환·NULL·legacy 테이블을 먼저 실패하는 테스트로 재현하고 공통 함수를 구현한다. `AccountLocale`은 frozen dataclass이며 지원 밖 값을 거절한다.
- [x] `read_account_locale`는 두 값을 같은 SELECT로 읽고, `update_account_locale`는 두 컬럼의 명시적 SQL UPDATE와 기존 커밋 경계를 사용한다. 기존 content/preferred writer는 호환 adapter로 위임한다.
- [x] 부모가 제공한 동기식 `account_locale_for_member(Member)`로 GET·프로필 응답을 projection한다. null 미선택과 네 언어 쌍, preferred-only 이전 앱·content-only 게스트·최신 두 요청의 실패/재시도를 검증한다.
- [x] resolver·Voice·chat의 새 세션 조회를 공통 규칙으로 연결한다. DB 실패·없는 Voice/콘텐츠·기존 run 재사용·저장 요청 복구·명시 query 조회를 회귀 검증한다.
- [x] PostgreSQL 두 연결 동시 writer의 last-commit 원자성, 후보 이후 사용자 변경의 보정 제외, 배치 롤백을 검증한다. in-memory SQLite로 이 gate를 대체하지 않는다.
- [x] runbook·ADR supersession·raw/index/log의 문서 검증을 수행한다. 소스 저장소의 기존 uncommitted wiki·2026-10-12 문서는 먼저 복사해 보존한 상태다.
- [x] 부모가 통합 테스트 결과와 실제 Stage A 변경 경계를 확인한다. 검증된 코드 계약과 운영 반영은 별도로 기록한다.

## Data Transition: After Full Stage A Fleet

- [ ] 모든 API·worker·batch·기존 writer가 A로 교체된 실제 digest를 확인한다. 실제 배포 없이 소스 변경만으로 이 항목을 체크하지 않는다.
- [ ] 기본 dry-run의 환경·후보 수를 검토한 뒤 명시 apply·expected-count·새 0600 백업으로 적용한다. 백업 fsync 전 커밋과 후보 수 불일치 쓰기를 금지한다.
- [ ] ID·당시 preferred/content 쌍의 NULL-safe 조건부 UPDATE를 배치 단위로 커밋한다. 완료 배치를 보존하고 경합 행을 다시 점검해 후보가 0이어야 B로 진행한다.
- [ ] NULL/ko 미선택 계정·기존 통화·관계·진행도를 보존한다. B 이후에는 두 컬럼 보정 도구를 정기 실행하지 않는다.

## Stage B: Separate Runtime Release

- [x] `Member.content_locale` ORM mapping과 CHECK metadata를 제거하고 읽기·쓰기·응답 projection을 preferred-only로 바꾼다. legacy 함수는 이관 도구에만 남긴다.
- [x] 인증·회원 조회·신규 INSERT·API·worker·batch·admin·seed·manual task의 직접/암묵 ORM 컬럼 참조를 조사한다. Backoffice Member는 두 locale를 매핑하지 않으므로 새 필드를 추가하지 않는다.
- [x] B artifact에 DROP migration이 없음을 확인한다. DB의 deprecated 컬럼 default/NOT NULL은 신규 B 회원 INSERT를 허용해야 한다.
- [x] 컬럼 없는 disposable PostgreSQL에서 B의 인증·회원·새 통화·worker 복구·seed 호출 계약을 확인한다.
- [ ] 실제 B 이상 fleet·활성 task definition·예약/수동 job·rollback/scale-out template의 digest를 기록한다.


## Stage C: Separate Contract Release

- [x] 실제 Alembic head를 재확인해 후속 revision을 추가한다. 초기 `84630`의 head는 `136_device_morning_call_alarms`였으나, 부모가 확인한 upstream `52d377134ac0071995444aad53a5f679e4a83e7b`에는 `137_media_app_hidden`이 있다. 통합 A/B의 head는 137이며 C revision은 `138_drop_member_content_locale`, down_revision은 `137_media_app_hidden`이다. 기존 파일을 수정하지 않는다.
- [ ] B fleet 외부 gate와 NULL/non-ko 데이터 손실 가드를 통과한 뒤 제한된 lock/statement timeout으로 DROP한다. migration 자체가 fleet 상태를 안다고 가정하지 않는다.
- [x] 실제 PostgreSQL의 upgrade·거절·downgrade와 현재 preferred locale projection, NULL 보존, default/NOT NULL/CHECK 복원을 검증한다.
- [x] C 삭제 후 B 코드의 인증·회원·새 통화·worker·seed를 disposable PostgreSQL에서 확인한다.
- [ ] 대상 환경의 B/C 실행 이미지로 인증·회원·새 통화·worker·admin·seed를 확인한다. 과거 A 자동 rollback을 금지한다.
- [x] `docs/schema.sql`·`docs/erd.html`·`docs/api-spec.html`을 실제 삭제 schema와 API 호환 필드를 구분해 갱신한다. A 문서 작업에서는 이를 수정하지 않는다.

## Hindi Acceptance: Independent Gate

- [ ] 대상 환경의 활성 캐릭터마다 실제 발행된 `hi` 콘텐츠·발행 Hindi Voice·UUID/언어 매핑을 확인한다. 기존 Backoffice readiness 절차를 따른다.
- [ ] 실제 이전 앱·게스트·최신 앱의 초기 언어와 계정 복원을 확인한다. WEB의 기존 `node --test src/api/memberApi.test.js`와 iOS/Android 계약도 검증한다.
- [ ] `hi-IN/hi` 계정 GET 뒤 **새** 영상통화에서 요청 locale·Voice UUID·실제 채팅 답변·음성을 확인한다. 기존 한국어 통화의 재개 pin 보존도 확인한다.
- [ ] 구조 전환과 Hindi 서비스 수용을 별도로 완료 처리한다. 임시 UUID·mock·제작 코드·번역 파일 존재를 실제 발행/통화 증거로 사용하지 않는다.

## Documentation Checks

문서 검증은 wiki 형식·링크·언어·raw catalog·skill 동기화·diff 공백 검사로 수행한다. 제품 동작과 운영 gate의 통과 여부는 부모 담당자의 별도 증거로 기록한다.

| Check | Evidence |
|---|---|
| LLMWiki validation | `.venv/bin/python scripts/llmwiki validate`가 통과했다. 기존 다른 문서의 source mtime와 policy review_after 경고는 남아 있다. |
| Agent skill synchronization | `.venv/bin/python scripts/sync-agent-skills --check`가 통과했다. |
| Diff whitespace | `git diff --check`가 통과했다. |

전체 코드·실제 PostgreSQL·실행 이미지·C migration·실제 Hindi 검증은 해당 담당자의 증거가 필요하다. 문서 검사 통과를 제품 테스트 통과로 취급하지 않는다.

## Local Evidence

A 릴리스는 최신 원격 `52d3771` 위에서 관련 테스트 248개가 통과했다. A/B artifact의 Alembic head는 `137_media_app_hidden`이며 DROP revision은 C에만 추가한다. 운영 fleet·데이터 이관·실제 Hindi 검증은 수행하지 않았다.

B 통합 회귀 282개와 C disposable PostgreSQL 검증 15개가 통과했다. C만 `138_drop_member_content_locale`을 포함하며 A/B의 head는 137이다. 최종 전체 스위트는 PostgreSQL 두 전용 URL을 명시해 실행했고 3,158개가 실패·건너뛰기 없이 통과했다(462.40초). A/B/C 독립 코드 검토에서 수정이 필요한 결함은 발견되지 않았다. 웹 18개·iOS 16개·Android 17개의 기존 계약 테스트도 통과했다. 1,521개 경고는 주로 SQLite FK 순환 및 라이브러리 폐기 예고이며 실패는 아니다.
