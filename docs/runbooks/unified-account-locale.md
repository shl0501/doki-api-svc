# Unified Account Locale Runbook

**Date:** 2026-10-13이며 Asia/Seoul을 기준으로 한다.

**Current implementation stage:** `C`이며 로컬 구현·검증 단계다. 운영 배포 단계나 완료한 데이터 이관을 뜻하지 않는다.

**Authority:** 사용자가 승인한 `2026-10-13-prd.md`와 `2026-10-13-lld.md`가 설계 기준이다. 원문은 `/Users/johnhuh619/Documents/Codex/2026-10-12/new-chat/outputs/unified-account-locale/`에 있다. [현재 구현 계획](../superpowers/plans/2026-10-13-unified-account-locale.md)과 [ADR-0023](../../llmwiki/decisions/ADR-0023-account-content-locale.md)을 함께 읽는다.

2026-10-12의 두 컬럼 영구 유지 계획은 대체되었다. A 릴리스에서는 전환 호환을 위해 `member.preferred_locale`과 `member.content_locale`을 임시로 함께 저장한다. 최종 구조는 preferred locale 하나이며, B의 전체 런타임 교체와 C의 별도 컬럼 삭제를 순서대로 수행해야 한다. 이번 작업에서는 서비스 DB 조회·보정, 배포, 이미지 발행, 외부 게시를 수행하지 않는다.

## Account and API Contract

| Preferred locale | Derived content locale |
|---|---|
| `ko-KR` | `ko`로 변환한다. |
| `en-US` | `en`으로 변환한다. |
| `ja-JP` | `ja`로 변환한다. |
| `hi-IN` | `hi`로 변환한다. |
| `NULL` | 미선택 상태를 유지하고 `ko`를 사용한다. |

기존 `PATCH /api/v1/members/me/preferences`의 한 필드 Union 계약을 유지한다. preferred-only 요청과 content-only 요청은 같은 계정 선택을 저장하고 각 요청의 기존 응답 형태를 반환한다. 두 필드·null·빈 body·추가 필드·지원 밖 값은 422다. GET과 프로필 응답은 두 언어 필드를 계속 제공하며, 일반 프로필 변경·소셜 로그인은 언어를 초기화하지 않는다. GET은 보정 UPDATE를 수행하지 않는다.

신규 회원과 게스트의 `preferred_locale=NULL`을 유지한다. 초기 기기 언어 저장은 기존 앱 요청으로 완료한다. 서버는 IP·기기 정보·채팅 문장에서 언어를 추론하지 않는다. 공개 프로필·탐색의 명시적인 `?locale=`는 해당 조회만 바꾸며 계정에 저장하지 않는다. 비회원 기본값과 번역 누락의 기존 한국어 폴백을 유지한다.

새 대화·통화는 조회한 계정 언어로 같은 locale의 Voice를 고르고 `locale`·`voiceId`를 고정한다. 진행 중인 run은 다음 진입 때 계정 언어와 다르면 chat-svc `POST /v1/runs/{id}/locale`로 같은 run을 새 언어·Voice로 전환하고(ADR-0023 2026-10-21 개정), 그 run에 묶인 `session_request.body`의 locale·voiceId도 맞춘다. 멱등 키는 다시 계산하지 않는다. 회원 부재·계정 DB 오류는 새 세션을 막고, 없는 Voice는 `409 VOICE_LANGUAGE_NOT_AVAILABLE`, 없는 대화 콘텐츠는 기존 `LOCALE_NOT_AVAILABLE`로 전달한다. DB 오류를 한국어 기본값으로 숨기지 않는다.

## Stage A: Compatibility

두 컬럼을 같은 SELECT에서 읽고 `preferred_locale_from_legacy`로 해석한다. 명시적인 preferred locale이 항상 우선한다. 두 컬럼을 명시한 UPDATE 한 번과 기존 커밋 경계 한 번으로 저장하며 ORM dirty tracking에만 의존하지 않는다. 같은 값을 다시 선택해도 두 컬럼을 UPDATE에 포함해야 한다. 응답의 Member projection은 `account_locale_for_member(Member)`를 사용한다.

| Before | Resolved preferred | Resolved content | Repair |
|---|---|---|---|
| `hi-IN / ko` | `hi-IN`을 유지한다. | `hi`를 사용한다. | 호환 콘텐츠 값을 보정한다. |
| `en-US / ja` | `en-US`를 유지한다. | `en`을 사용한다. | 호환 콘텐츠 값을 보정한다. |
| `NULL / en` | `en-US`로 해석한다. | `en`을 유지한다. | 비기본 선택을 preferred locale로 이관한다. |
| `NULL / ja` | `ja-JP`로 해석한다. | `ja`를 유지한다. | 비기본 선택을 preferred locale로 이관한다. |
| `NULL / hi` | `hi-IN`으로 해석한다. | `hi`를 유지한다. | 비기본 선택을 preferred locale로 이관한다. |
| `NULL/ko` | `preferred_locale=NULL`을 유지한다. | `ko`를 사용한다. | 후보에서 제외한다. |

A 이미지에는 DROP migration을 포함하지 않는다. A 배포 후 모든 API·worker·기존 locale writer의 실행 이미지 교체를 확인한 뒤 데이터 보정을 시작한다. 롤링 중 남은 구버전 독립 writer가 보정된 쌍을 다시 분리할 수 있으므로 API 일부의 성공만으로 이 gate를 통과하지 않는다.

## Data Transition: Stage A Only

이 절차는 두 컬럼이 있는 Stage A 전용이다. 실제 parser의 환경 선택은 `local | test | dev | staging | production`이며 아래 `staging`은 형식 예시이고 운영 실행 승인이 아니다. 실행 전 `.venv/bin/python -m scripts.reconcile_member_locales --help`를 확인한다. 승인한 환경을 명시하고 기본 dry-run에서 후보 수·변경 전후 쌍·NULL/ko 제외 수를 점검한다.

연결은 **명시적으로 제공한 `MEMBER_LOCALE_DATABASE_URL`**의 `postgresql+asyncpg` URL만 사용한다. `.env`나 application DB 기본값을 재사용하지 않는다. 환경 선택 flag만으로 대상 DB 주소가 바뀌거나 검증되었다고 가정하지 말고 운영자가 대상과 승인 범위를 별도로 확인한다. 실제 연결값은 안전한 실행 환경에서 주입하며 command/log/backup에 저장하지 않는다.

```bash
.venv/bin/python -m scripts.reconcile_member_locales --environment staging --batch-size 500
.venv/bin/python -m scripts.reconcile_member_locales --environment staging --batch-size 500 --apply --expected-count <reviewed-candidate-count> --backup-file <restricted-new-backup-file> --stage-a-fleet-confirmed
```

1. 실제 이미지가 전부 A이며 독립 writer가 없는지 fleet gate를 확인한 뒤 운영자가 `--stage-a-fleet-confirmed`를 명시한다. 이 flag는 확인 기록이며 CLI 자체가 fleet digest를 조회한 증거가 아니다. 후보의 명시적 preferred locale을 우선하고, NULL/non-ko만 이관한다. NULL/ko는 실패나 필수 보정 대상이 아니다.
2. apply 직전 후보 수를 다시 세고 `--expected-count`와 다르면 쓰기 전에 종료한다. dry-run 때의 수를 자동 승인으로 쓰지 않는다. 목록 전체를 장기 잠금으로 잡아 사용자 PATCH를 막지 않는다.
3. `--backup-file`을 새 접근 제한 파일로 생성하고 mode `0600`을 확인한다. 회원 ID·변경 전후 언어 쌍만 기록한다. 각 배치 기록의 flush·fsync가 성공한 뒤 DB를 커밋하며, 백업 생성·권한·디스크 반영이 실패하면 해당 배치를 쓰지 않거나 롤백한다. 기존 백업을 덮어쓰지 않는다. 백업에는 시도했으나 아직 커밋되지 않았거나 실패로 롤백된 배치 기록이 남을 수 있다. 백업 행 수를 적용 성공 수로 간주하지 않고 실행자의 committed count·중단 위치와 대조한다.
4. 후보 조회 후 사용자 설정이 바뀐 행은 조건부 UPDATE로 제외한다. ID와 당시 두 값이 모두 같아야 하며 NULL 비교는 `IS NOT DISTINCT FROM`을 사용한다. 적용 함수는 커밋하지 않고 실행자가 배치 단위로 커밋한다.
5. 기본 `--batch-size 500`의 잠금 시간과 처리량을 대상 규모에 맞춰 사전 검증한다. 배치 DB 오류는 그 배치만 롤백하며, 완료한 이전 배치와 백업을 보존하고 성공·경합·중단 위치를 기록한다.
6. 남은 경합 행은 다시 dry-run하고 승인한 예상 수로 재실행한다. 최종 후보가 0이어야 B로 넘어간다. 새 사용자 선택으로 이미 정합한 행은 다시 쓰지 않는다.

```sql
UPDATE member
SET preferred_locale = :after_preferred, content_locale = :after_content
WHERE id = :member_id
  AND preferred_locale IS NOT DISTINCT FROM :before_preferred
  AND content_locale = :before_content;
```

Stage B 이후에는 deprecated 콘텐츠 컬럼이 더 이상 동기화되지 않는다. B/C package는 Member ORM에 콘텐츠 컬럼이 없으므로 도구가 `stage_a_package_required`로 실행을 거절한다. DB에 legacy 컬럼이 남아 있다는 사실이나 fleet-confirmation flag로 이 package gate를 통과할 수 없다. A package에서도 실제 DB에 legacy 컬럼이 없으면 `legacy_columns_missing`으로 거절한다. 이 보정 도구를 반복 실행하거나 두 컬럼의 불일치를 정상성 지표로 삼지 않는다. C 직전의 NULL/non-ko 손실 방지 점검은 일반 쌍 동기화 작업과 구분한다. 진행 중인 통화·관계·진행도는 보정하지 않는다.

## Stage B: Single-column Runtime

B 코드는 로컬 별도 릴리스로 구현했다. 실제 B fleet 배포를 뜻하지 않는다. `Member` ORM의 `content_locale` mapping과 관련 CHECK metadata를 제거하고, 서비스 읽기·쓰기 및 응답 projection은 preferred locale만 사용한다. B 이미지에는 DROP migration을 넣지 않는다. DB에는 두 컬럼과 기존 content default/NOT NULL이 아직 남아 있어 B의 신규 INSERT가 가능하다.

일반 `select(Member)`도 ORM에 매핑된 모든 컬럼을 선택할 수 있다. 언어 helper만 바꾸고 B 완료로 선언하지 않는다. 인증·회원 조회·프로필 변경·신규 통화·worker 복구·seed·관리 도구를 컬럼이 없는 disposable PostgreSQL에서 검증한다. 이때 레거시 전환 도구·과거 migration 테스트만 두 컬럼 schema를 명시적으로 사용한다.

정상 서버는 DB에 남은 content 값을 읽지 않는다. B의 새 힌디어 회원도 deprecated 컬럼에는 default `ko`가 있을 수 있으며 이것은 B 장애의 지표가 아니다. 공통 `ContentLocale` 타입과 콘텐츠 테이블의 locale, 프로필 응답 필드, chat-svc run·통화 고정값, 약관 동의 언어는 유지한다.

## Fleet and Artifact Gates

[deploy/roles.yaml](../../deploy/roles.yaml)은 migration을 서비스 교체보다 먼저 실행한다. B 코드와 C DROP을 같은 이미지·배포로 합치지 않는다. C 전에 아래 모든 실행 주체의 실제 실행 중 `imageDigest`와 향후 실행될 활성 task definition·예약 job의 image digest를 확인해야 한다. 소스 revision, tag, desired count 또는 health 응답만으로 증명하지 않는다.

| Execution surface | Evidence required | Current observation |
|---|---|---|
| API fleet | 모든 RUNNING task의 환경·service·task definition revision·실제 `imageDigest`·B 이상 여부를 확인한다. rollout 완료와 구 task 종료도 기록한다. | 실제 fleet digest는 미확인이다. |
| worker fleet | API task의 `app.service_processes`가 실행하는 morning-call worker와 별도 call/finalization/reconciliation worker가 있다면 각각 포함한다. 실제 task digest와 자식 프로세스 실행 경로를 확인한다. | worker digest와 실행 fleet은 미확인이다. |
| batch and scheduled jobs | 현재 실행 중 one-off task와 비활성화하지 않은 예약·수동 job의 task definition image를 모두 확인한다. 예전 task definition을 다시 실행할 경로를 차단하거나 B 이상으로 갱신한다. | batch·예약 task definition은 미확인이다. |
| admin/backoffice | 별도 배포의 digest와 직접 DB 조회·쓰기 경로를 확인한다. locale을 매핑하지 않는 Member mirror도 컬럼 삭제 후 핵심 조회를 검증한다. | admin 실행 digest와 삭제 후 검증은 미확인이다. |
| migrate and seed | C migration runner와 migration 후 seed 및 아래 모든 deploy job의 digest·command를 확인한다. 동적으로 반사하는 schema와 회원 쓰기 경로도 검사한다. | migrate·seed 실제 실행 digest는 미확인이다. |
| rollback and autoscaling | 자동 rollback·수동 복구·scale-out template의 대상 이미지가 B 이상인지 확인하고, 컬럼을 참조하는 A/이전 버전으로 자동 복귀하지 않도록 한다. | rollback 허용 이미지 목록은 미확인이다. |

운영자는 환경별 증거에 관찰 시각(Asia/Seoul 또는 UTC), 실행 주체, service/task/job 식별자, task definition revision, command, 실제 digest, 호환 stage, 확인자, rollback digest를 채운다. digest는 `sha256:` 값 자체를 기록하며 임의 예시나 tag를 실제 값 대신 넣지 않는다. 아직 실제 digest를 확인하지 않았으므로 이 문서에는 성공한 fleet 행이 없다.

다음 조건을 모두 충족해야 C gate를 승인한다.

- 모든 API·worker·batch·admin·seed 실행 주체와 활성 task definition이 B 이상이어야 한다. 확인할 수 없는 주체는 gate를 미통과 상태로 둔다.
- B 배포 artifact의 Alembic head에 DROP revision이 없어야 한다. C artifact는 B 호환 코드를 유지하며 별도 DROP revision만 후속 포함한다.
- 자동 rollback 대상과 시작 템플릿은 B 이상이어야 한다. 운영자 console의 수동 실행 목록도 옛 task definition을 참조하지 않아야 한다.
- 컬럼이 없는 실제 disposable PostgreSQL에서 API/ORM·인증·새 통화·worker 복구·관리 조회·seed 계약이 통과해야 한다. mock/SQLite 통과나 skip을 이 gate의 통과로 기록하지 않는다.
- 데이터 보정 완료와 NULL/non-ko 손실 방지 점검이 통과해야 한다. migration 내부 SQL이 fleet digest를 검증할 수 있다고 가정하지 않는다.

## Consumer Inventory

아래는 2026-10-13 소스 읽기 기준 목록이며 실제 배포 inventory가 아니다. B/C 직전에 외부 scheduler·수동 script·장기 실행 worker도 환경 담당자와 대조한다. 모든 Member 전체 조회는 암묵적 ORM 컬럼 참조까지 점검한다.

| Consumer | Source and read-only finding | Required gate |
|---|---|---|
| Member API and preferences | `app/api/routes/members.py`, `app/services/member/preferences.py`, `profile.py`와 응답 schema가 언어를 읽거나 갱신한다. | A의 두 컬럼 원자 UPDATE와 B의 preferred-only projection을 검증한다. |
| Auth and member creation | `app/api/deps.py`, `app/api/routes/auth.py`, `app/services/member/upsert.py`가 Member 조회·생성·복원을 수행한다. | nullable 선택·게스트·재로그인·일반 Member ORM 조회를 컬럼 삭제 후 검증한다. |
| Public character/explore | `app/api/content_locale.py`, `app/api/routes/characters.py`, `explore.py`가 공통 계정 언어를 조회한다. | query 우선순위·비회원 `ko`·기존 번역 폴백·조회 무쓰기를 보존한다. |
| New chat/call and recovery | `app/services/character/voice_lookup.py`, `chat_svc.py`, `app/services/conversation/call_session.py`가 새 세션 언어와 Voice를 고정하고 저장된 요청을 복구한다. | DB 오류·없는 Voice/콘텐츠·기존 run·응답 유실 복구를 검증한다. |
| API child worker | `app/service_processes.py`는 `app.server`와 `app.morning_call_worker`를 같은 task의 별도 프로세스로 실행한다. | 같은 이미지라는 소스 근거와 실제 task digest를 연결하고 예약 수락·통화 경로를 확인한다. |
| Other workers and batch | `app/main.py`는 finalization/payment worker를 시작한다. `app/services/conversation/finalization_worker.py`, `app/services/payment/worker.py`, 수동 script 및 환경의 추가 task definition도 점검한다. 별도 worker의 실제 배치는 환경에서 확인해야 한다. | 같은 API task의 background worker와 별도 task를 모두 포함해 drain/restart, 신규 실행 템플릿, 삭제 후 ORM 동작을 확인한다. |
| Deploy migrate/seed | `deploy/roles.yaml`의 `migrate`와 `seed`가 서비스 교체 전 실행된다. `scripts/seed.py`의 `_reflect`는 실제 DB schema를 반사하며 `member`는 콘텐츠 기본 `SEED_TABLES`가 아니라 제외하는 회원 데이터 목록에 있다. | 회원 포함 export 등 비기본 경로, 오래된 번들 key의 누락 컬럼 처리, C 뒤 seed load를 검증한다. 운영 export를 실행하지 않는다. |
| Other deploy jobs | `relocate-media`, `stage-intro-panels`, `content-media`, `call-clips`, `audience-flags`, `profile-photos`, `character-media`를 `deploy/roles.yaml`에서 확인했다. | 직접 locale를 쓰지 않는 job도 모델 import·반사 schema·공통 세션 경로를 검사하고 B 이상 job digest를 확인한다. |
| Local mirror/schema generator | `scripts/localdb.py`는 `Base.metadata.sorted_tables`와 `create_all`로 schema를 만들고 실제 DB와 공통인 컬럼만 복사한다. 자동으로 모든 DB schema와 같다는 기존 설명은 B의 두 컬럼 DB에서 성립하지 않는다. | B에서 새 mirror에는 콘텐츠 컬럼이 없음을 문서화하고 C disposable schema로 생성·복사를 검증한다. 이번에는 읽기만 수행한다. |
| Backoffice Member mirror | 외부 저장소 `backoffice/api-svc/app/models/member/member.py`의 Member는 preferred/content locale 둘 다 매핑하지 않는다. | 불필요한 locale 필드를 추가하지 않는다. 해당 이미지의 일반 회원 admin 조회·쓰기와 C schema의 호환을 검증한다. |
| Backoffice schema alignment generator | `backoffice/api-svc/tests/test_platform_schema_alignment.py::test_consolidated_stage_models_match_api_service`는 subprocess의 ORM metadata를 columns/indexes/unique/FK로 변환해 제품 저장소와 비교한다. 비교 names에는 `member`가 없어 Member locale를 검증하지 않는다. | 기존 단계/클립 차이와 locale 안전성을 구분한다. 경로/DEBUG 조건을 갖춘 별도 검증이 필요하며 이 테스트를 통과했다는 증거는 아직 없다. |
| Schema and HTML reference docs | `docs/schema.sql`, `docs/erd.html`, `docs/api-spec.html`은 A의 저장 두 컬럼 및 기존 API 필드를 설명하는 자료다. 읽은 `scripts/`에는 이 HTML/DDL을 자동 갱신하는 전용 generator가 없다. | C 작업 소유자가 저장 컬럼 삭제와 API 호환 필드를 구분해 갱신한다. 이 문서 작업에서는 수정하지 않는다. |
| CI and disposable DB fixtures | `.github/workflows/ci.yml`은 PostgreSQL 16과 `MIGRATION_TEST_DATABASE_URL`만 선언한다. 새 concurrency gate는 `FINALIZATION_TEST_DATABASE_URL`도 필요하다. | disposable DB 변수 둘을 명시하고 skipped PostgreSQL 테스트를 미통과로 기록한다. application DB 설정을 사용하지 않는다. |

Backoffice의 기존 Hindi 안내는 locale와 무관한 단계/클립 metadata 정합성 실패를 기록한다. 그 과거 기록을 현재 clone의 실패나 성공으로 재사용하지 않으며 해당 정합성 테스트 기대값을 완화하지 않는다. `member.content_locale` 문자열 검색에서 콘텐츠 enum, API wire field, 과거 migration, 저작 콘텐츠 테이블은 런타임 회원 컬럼 참조와 구분한다.

## Stage C: Contract Migration

C는 전체 B fleet gate 뒤의 별도 후속 배포다. 초기 조사 baseline `84630fe5e92aa215f5904c59aa21458ef18615bb`의 head는 `136_device_morning_call_alarms`였다. 부모가 FETCH_HEAD로 확인한 upstream `52d377134ac0071995444aad53a5f679e4a83e7b`에는 후속 `137_media_app_hidden`이 있으므로, 통합 A/B의 head는 137이고 별도 C revision은 `138_drop_member_content_locale`, down_revision은 `137_media_app_hidden`이다. A 작업 사본에 이 upstream을 통합했고 A/B artifact head는 137이다. 운영 실행 직전에 대상 artifact의 실제 head를 다시 확인한다. 기존 migration을 수정하지 않는다.

1. 위 fleet gate·B 이상 rollback image·삭제 후 disposable PostgreSQL 계약을 확인한다. migration이 서버 교체보다 먼저 실행되므로 C를 통해 아직 남은 A 서버를 교체하려 하지 않는다.
2. `preferred_locale IS NULL AND content_locale <> 'ko'` 행이 하나라도 있으면 DROP 전에 실패해야 한다. 비기본 legacy 언어가 손실될 수 있다. 원인을 확인하고 승인한 절차로 보존한 뒤 재점검한다. NULL/ko는 허용한다.
3. 같은 트랜잭션에 `lock_timeout=5s`, `statement_timeout=30s`를 설정하고 사전 부하·잠금 검증 결과를 대조한다. 잠금 충돌은 배포를 중단·재시도하며 다른 세션을 강제 종료하지 않는다.
4. `ck_member_content_locale`와 `member.content_locale`만 제거한다. preferred CHECK·nullable 선택과 콘텐츠/세션 테이블은 유지한다.
5. 실제 새 head와 컬럼·CHECK 부재를 확인하고 B/C 이미지의 인증·GET/PATCH·새 통화·worker 복구·seed smoke를 실행한다. migration 실패 시 트랜잭션을 롤백하고 B를 유지한다.

RDS 엔진 재시작은 이 절차에 포함하지 않는다. 컬럼 부재 확인을 위해 운영 DB를 이번 로컬 구현 작업에서 조회하지 않는다.

## Rollback

| Failure point | Recovery |
|---|---|
| A regression before DROP | 데이터 작업을 중단하고 이전 schema에서 서비스 복구를 평가한다. 독립 설정 버전으로 되돌리면 불일치가 다시 생길 수 있으므로 재점검한다. |
| Reconciliation failure | 실패한 배치를 롤백하고 완료 배치·백업을 보존한다. 남은 후보를 새 dry-run·예상 수·조건부 UPDATE로 재시도한다. |
| B regression before DROP | A로 복귀할 수 있다. 명시적 preferred locale을 우선하는 A이므로 B가 갱신하지 않은 content 값이 현재 선택을 지배하지 않아야 한다. |
| C migration failure | DB 트랜잭션을 롤백하고 B 호환 fleet를 유지한다. 부분 성공이나 컬럼 삭제 완료로 기록하지 않는다. |
| Service recovery after DROP | B 이상 이미지로 복구한다. A가 필요하면 schema downgrade를 먼저 완료한 뒤 A를 실행한다. 컬럼이 없는 상태에서 A/독립 설정 버전을 자동 실행하지 않는다. |

schema downgrade는 nullable `content_locale`을 추가하고 **현재** `preferred_locale`의 네 쌍 매핑으로 채운다. NULL 계정은 `ko`로 채운 뒤 이전 default `ko`·NOT NULL·네 콘텐츠 코드 CHECK를 복원한다. 현재 계정 선택·기존 session pin은 변경하지 않는다. 이것은 schema projection 복원이며 과거의 독립 언어 선택 복원이 아니다.

백업에서 과거 preferred locale를 회원에게 자동으로 돌려쓰는 reverse overwrite는 금지한다. 설정 버전이 없어 값이 같아도 보정 이후 사용자가 같은 언어를 다시 선택했는지 판단할 수 없다. 현재 사용자 선택을 유지한 schema 복원이 기본 복구다. 개별 계정 복원은 별도 근거로 검토하며, 이후 정상 거래·대화를 함께 되돌리는 전체 RDS 복원을 일반 rollback으로 사용하지 않는다.

## Validation Gates

로컬 검증은 기존 `.venv/bin/python -m pytest`를 사용하고 설치를 수행하지 않는다. 처음 실패한 테스트와 구현 후 통과한 테스트를 분리해 기록한다. 아래 PostgreSQL gate는 승인된 disposable DB만 사용하며 환경 변수에 들어가는 실제 연결값은 이 문서에 저장하지 않는다. 테스트용 DB 준비와 실제 테스트 통과를 구분해 기록한다.

```bash
.venv/bin/python -m pytest tests/services/test_account_locale.py tests/routes/test_member_preferences.py tests/routes/test_members_me.py -q
.venv/bin/python -m pytest tests/services/test_member_locale_reconciliation.py tests/integration/test_account_locale_postgres.py -q
.venv/bin/python -m pytest tests/services/test_voice_lookup.py tests/test_chat_svc_locale.py tests/services/test_call_session.py tests/test_resumable_call_contract.py -q
.venv/bin/python -m pytest tests/routes/test_character_profile.py tests/routes/test_explore.py -q
.venv/bin/python -m pytest tests/migrations/test_drop_member_content_locale_migration.py -q
.venv/bin/python -m pytest -q
.venv/bin/python scripts/llmwiki validate
.venv/bin/python scripts/sync-agent-skills --check
git diff --check
```

C migration 명령의 파일이 아직 없는 A/B artifact에서는 C 구현 예정으로 기록한다. A/B 이미지에 DROP 파일을 넣어 테스트 목록을 만족시키지 않는다. concurrency 변수는 `FINALIZATION_TEST_DATABASE_URL`, migration 변수는 `MIGRATION_TEST_DATABASE_URL`이다. SQLite는 실제 PostgreSQL 동시 커밋·조건부 보정 경합·잠금·DROP/downgrade의 대체 증거가 아니다.

| Requirement | Acceptance gate |
|---|---|
| R-01, R-03 | 네 쌍 변환, 기존 요청·응답·401/404/422, preferred-only 이전 앱·content-only 게스트·최신 두 요청을 검증한다. |
| R-02, R-10 | B artifact의 DROP 부재, 실제 fleet digest, C 별도 migration·삭제 후 ORM/seed·downgrade를 검증한다. |
| R-04, R-05, R-08 | 같은 locale의 Voice·새 session pin, 기존 run·응답 유실 복구, DB 오류·Voice/콘텐츠 누락 시 실패를 검증한다. |
| R-06, R-07, R-11 | NULL/non-ko 이관·NULL/ko 보존, last-commit 원자 저장, 후보 이후 사용자 변경 제외·계정 격리·기기 초기화를 검증한다. |
| R-09 | 명시 query의 조회 한정 동작·무쓰기·비회원 기본값·기존 번역 폴백을 검증한다. |
| R-12 | 발행 Hindi 콘텐츠·Voice와 실제 새 영상통화의 채팅·오디오를 검증한다. |

기존 WEB `node --test src/api/memberApi.test.js`와 iOS/Android의 locale contract·초기 복원을 대상 앱 코드에서 검증한다. 실제 이전 앱 설치 버전은 별도 기록한다. 이번 docs 검증은 플랫폼 앱 동작 검증을 대신하지 않는다.

## Hindi Acceptance

운영자는 Backoffice의 `docs/runbooks/hindi-locale.md`, `voice-svc/docs/HINDI-READINESS.md`를 따라 대상 활성 캐릭터마다 발행된 chat-svc `hi` 콘텐츠와 발행된 실제 Hindi Voice를 확인한다. Voice metadata의 language, 재생 가능한 발행 음성, `character_voice_language.language='hi'` 매핑의 UUID를 함께 검증한다. mock·임시 UUID·제작 코드 존재는 readiness 증거가 아니다. seed load는 기존 캐릭터 Voice 매핑을 덮지 않는다.

힌디어 선택 → 계정 GET `hi-IN/hi` → 새 영상통화 → 저장 요청의 `locale=hi`와 같은 언어 Voice UUID → 채팅 전송 → 실제 힌디어 답변·음성 순서로 수용 증거를 남긴다. 기존 한국어 통화는 재개 시 한국어 pin을 유지하는지 확인하고, 새 힌디어 통화를 만들려면 기존 통화를 종료한다. 준비가 부족하면 언어 제공 오류를 확인하고 해당 gate를 열어 둔다.

회원 ID를 metric label로 추가하지 않고 대화 본문·token·연결 문자열을 log에 남기지 않는다. stage·실제 배포 digest·선택 코드·새 세션 locale·Voice 누락 오류·보정 성공/경합 수만 기존 관측 체계로 확인한다. 구조 전환 완료와 실제 Hindi 서비스 완료를 따로 기록한다.

## Evidence Ledger

| Evidence | Status | Required completion record |
|---|---|---|
| Stage A local implementation | 별도 A 커밋에서 최신 원격 통합 후 관련 테스트 248개가 통과했다. PostgreSQL 동시성·보정·복구를 포함하며 운영 적용은 하지 않았다. | 대상 revision·테스트 이름·red/green·환경을 기록한다. |
| Full backend regression | PostgreSQL 전용 migration·async URL을 함께 명시한 전체 pytest 3,158개가 실패·건너뛰기 없이 통과했다(462.40초). | 검증 revision과 환경 및 전체 결과를 기록한다. |
| Existing client contracts | 웹 18개·iOS 16개·Android 17개가 통과했다. 설치된 이전 앱이나 실제 Hindi 통화의 증거는 아니다. | 실제 설치 버전과 배포 환경의 별도 수용 결과를 기록한다. |
| Independent code review | A/B/C 코드 검토를 승인받았고 수정이 필요한 결함은 발견되지 않았다. | 운영 gate는 별도 확인한다. |
| Documentation validation | wiki 형식·링크·raw catalog·skill 동기화·diff 검사 결과는 현재 구현 계획에 남긴다. | 실제 wiki validation·skill sync·diff check 결과를 기록한다. |
| PostgreSQL atomic writes and repair races | 전용 PostgreSQL 16에서 A의 원자 저장·보정과 B의 컬럼 유무별 동시 저장·B CLI 거절을 검증했다. B 통합 회귀 282개가 통과했다. | 실제 동시 커밋·보정 경합·배치 롤백 결과를 기록한다. |
| Stage A fleet/data transition | 운영 digest 조회와 DB 보정은 미수행했다. | 모든 A 실행 주체 digest와 dry-run/apply/경합/잔여 수를 기록한다. |
| Stage B fleet and rollback digests | B 코드를 별도 로컬 릴리스로 준비했다. 운영 image digest·fleet 배포·자동 rollback 확인은 미수행했다. | 전체 B 이상 fleet 및 활성 실행 템플릿·rollback digest를 기록한다. |
| Stage C PostgreSQL upgrade/downgrade | disposable PostgreSQL의 upgrade·거절·downgrade·인증·회원·새 통화·worker 복구·seed 검증 15개가 통과했다. 운영 적용·대상 규모의 부하 점검은 미수행했다. | 실제 head·컬럼/CHECK·NULL 보존·손실 가드·복구 결과를 기록한다. |
| Hindi published readiness and real call | 실제 발행·캐릭터 매핑·Hindi 채팅/음성 수용은 미수행했다. | 대상 환경·캐릭터·콘텐츠 revision·실제 Voice·새 통화 결과를 기록한다. |

열려 있는 gate를 mock 테스트나 준비된 도구로 완료 처리하지 않는다. 검증 결과를 반영할 때도 실제 확인한 범위와 미수행 범위를 구분한다.
