# Unified Account Locale Design

**Status:** `superseded`이며 아래 본문은 2026-10-12의 검토 이력이다. 구현 지침으로 사용하지 않는다.

**Superseded by:** [2026-10-13 Unified Account Locale Plan](../plans/2026-10-13-unified-account-locale.md)과 사용자가 승인한 `2026-10-13-prd.md`·`2026-10-13-lld.md`가 이 문서를 대체한다. 원문은 `/Users/johnhuh619/Documents/Codex/2026-10-12/new-chat/outputs/unified-account-locale/`에 있다.

두 컬럼의 영구 유지는 폐기되었다. Stage A에서만 임시로 함께 읽고 쓰며, B의 ORM/런타임 참조 제거 뒤 별도 C 릴리스에서 컬럼을 삭제한다. NULL/en·ja·hi는 비기본 선택을 보존하고 NULL/ko는 미선택 NULL을 유지한다. 아래의 NULL/ko에서 명시 한국어를 도출하는 지침은 적용하지 않는다.

보정 백업의 reverse overwrite는 수행하지 않는다. 현재 계정 선택을 유지한 schema 복원이 기본 복구다. 컬럼 삭제 뒤에는 B 이상 이미지로 복구하거나 schema downgrade를 먼저 수행한 뒤 A를 실행한다. 아래의 컬럼 삭제 제외·migration 불필요·백업 언어 자동 복원 지침은 대체되었다.

## Historical Text

아래 원문은 소스 저장소의 미커밋 문서를 복사한 이력이며, 소스 저장소 자체는 수정하지 않았다.

**Status:** 구현 전 검토용 초안이다.

**Baseline:** api-svc `84630fe5e92aa215f5904c59aa21458ef18615bb`와 2026-10-12에 갱신한 관련 저장소의 원격 main을 기준으로 한다.

## Goal

앱에서 선택한 언어 하나가 화면, 새 대화, 새 영상통화의 콘텐츠와 음성에 일관되게 적용되도록 서버의 계정 언어 규칙을 통합한다. 기존 앱의 API 요청과 DB 컬럼은 유지한다.

## Evidence and Current Behavior

`preferred_locale`을 바꾸는 경로는 화면 언어만, `content_locale`을 바꾸는 경로는 콘텐츠 언어만 저장한다. 통화의 Voice 선택과 새 chat-svc 세션은 `content_locale`을 읽는다. 조사한 환경에서는 힌디어 화면 언어와 한국어 콘텐츠 언어가 함께 저장되어 있었고, 새 통화 요청에도 한국어가 고정되었다. 힌디어 콘텐츠는 존재했으므로 이 사례를 프롬프트 번역 누락으로 판단하지 않는다.

최신 frontend는 두 요청을 순서대로 보내지만, 이전 앱은 화면 언어만 저장할 수 있다. 두 필드의 독립성을 요구하는 기존 테스트와 ADR-0023은 현재 구현의 근거이며, 이번 계획은 그 제품 규칙을 명시적으로 변경한다. 특정 기기에 설치된 앱 버전과 당시 요청 실패 여부는 확정하지 않았다.

## Canonical Account Language

값이 있는 `preferred_locale`을 사용자의 계정 언어 선택으로 삼는다. `content_locale`은 기존 API와 세션이 요구하는 언어 코드로 변환한 호환 값이다. 두 컬럼의 저장 공간은 유지하지만, 서로 다른 설정으로 취급하지 않는다.

| Account selection | Compatible content code |
|---|---|
| `ko-KR` | `ko` |
| `en-US` | `en` |
| `ja-JP` | `ja` |
| `hi-IN` | `hi` |

기존 행의 `preferred_locale`이 NULL이면 현재의 유효한 `content_locale`을 유지하고 대응하는 화면 언어를 도출한다. 따라서 NULL/en 계정을 한국어로 바꾸지 않는다. 두 값이 충돌하면 명시적으로 저장된 화면 언어가 우선한다. 기기 언어, IP, 채팅 입력 문장으로 계정 언어를 추론하지 않는다. 지원하지 않는 값이나 조회 실패는 새 대화 생성을 막는다.

## Write and Read Contract

- 기존 `PATCH /api/v1/members/me/preferences`의 `{"preferred_locale":"hi-IN"}` 요청은 두 컬럼을 `hi-IN/hi`로 저장한다.
- 같은 endpoint의 `{"content_locale":"hi"}` 요청도 두 컬럼을 `hi-IN/hi`로 저장한다. 게스트와 콘텐츠 코드만 보내는 앱을 지원한다.
- 요청별 기존 응답 형태, 인증, 계정 격리, 422 검증은 유지한다. 두 필드를 한 요청에 넣는 새 형식을 추가하지 않는다.
- 두 컬럼을 명시한 SQL UPDATE 한 번과 커밋 한 번으로 저장한다. ORM의 변경 감지만 사용하면 한 값이 같을 때 그 컬럼이 UPDATE에서 빠질 수 있으므로 두 값의 원자성을 보장하는 근거로 삼지 않는다. 동시에 들어온 언어 변경은 마지막으로 커밋된 요청의 완전한 쌍을 남긴다.
- 읽기 경로는 공통 해석 함수를 사용한다. 데이터 보정 전에도 `hi-IN/ko`를 `hi-IN/hi`로 해석한다. GET 요청으로 DB를 수정하지 않는다.
- `GET /members/me`와 프로필 수정 응답도 같은 언어 쌍을 반환한다. NULL 계정의 응답은 콘텐츠 코드에 대응하는 화면 언어를 반환하므로 계정 복원은 기존 콘텐츠 언어를 따른다. 기기 언어보다 계정 언어가 우선하는 이 변화는 호환 테스트에 포함한다.
- 프로필·탐색의 명시적인 `?locale=` 조회는 기존대로 그 응답만 바꾼다. 계정이 없는 조회의 한국어 기본값도 유지한다.

## Session and Voice Boundary

새 대화와 새 영상통화는 공통 계정 언어를 읽어 chat-svc의 `locale`에 고정한다. 같은 결정으로 해당 언어의 Voice를 선택한다. 계정 설정을 변경해도 기존 run과 durable `session_request`의 `locale`, `voiceId`, 멱등 키를 다시 쓰지 않는다. 새 언어를 적용하려면 기존 통화를 종료하고 새 통화를 시작한다.

통화 생성이 설정 변경과 겹치면 생성 직전에 조회한 커밋된 언어를 사용한다. 기존 복구 절차와 재개 시 검증은 유지한다. 언어별 Voice가 없을 때는 기존 `409 VOICE_LANGUAGE_NOT_AVAILABLE`을 유지한다.

2026-10-12에 확인한 환경에는 대상 캐릭터들의 `hi` Voice 매핑이 없었다. 최신 backoffice에는 힌디어 제작 절차가 있으나 실제 제작·발행 완료의 증거와는 다르다. 대상 환경에서 캐릭터별 발행 Voice와 `hi` 매핑을 준비해야 영상통화의 최종 수용 검증을 통과할 수 있다. 참고 절차는 backoffice의 `docs/runbooks/hindi-locale.md`와 `voice-svc/docs/HINDI-READINESS.md`다.

## Stored Data Reconciliation

별도 점검 스크립트로 불일치 행과 NULL 행을 공통 해석 규칙에 맞춘다. 기본 실행은 dry-run이며 대상 환경·건수·변경 전후 언어를 보고한다. 적용은 운영자가 지정한 대상과 예상 건수를 확인한 뒤 수행한다.

보정은 조회 당시의 두 값과 현재 값이 모두 같은 행만 갱신한다. NULL 비교도 안전하게 처리하여 사용자가 그 사이에 바꾼 설정을 덮어쓰지 않는다. 변경 전 값은 회원 ID와 언어 쌍만 포함한 접근 제한 파일에 보관한다. 재실행은 이미 정리한 행을 바꾸지 않으며, 경합한 행은 다시 점검한다. 과거 통화, 관계, 진행도는 보정 대상이 아니다.

## Rollout and Recovery

힌디어 Voice 준비 상태를 확인하고, 모든 api-svc 인스턴스에 새 쓰기·읽기 규칙을 반영한 뒤 데이터 보정을 실행한다. 구버전 서버가 남아 있는 동안에는 두 필드의 독립 쓰기가 계속될 수 있으므로 보정을 먼저 완료했다고 간주하지 않는다.

스키마 변경이나 Alembic migration은 필요하지 않다. 서비스 버전은 기존 컬럼을 사용하는 이전 버전으로 되돌릴 수 있지만 이전의 독립 설정 동작도 돌아온다. 데이터까지 복원할 경우 변경 전 기록을 사용하고, 보정 후 사용자가 바꾼 행은 조건부 갱신으로 제외한다. 이는 운영 전환 계획이며 이번 문서 작성에서 실행하지 않는다.

## Scope and Acceptance

제품 코드 변경은 api-svc의 언어 저장과 조회에 집중한다. frontend·chat-svc·voice-svc의 계약 변경, 컬럼 삭제, 기존 migration 수정은 포함하지 않는다. backoffice의 기존 기능으로 음성을 준비하는 운영 작업은 실제 영상통화 검증의 선행 조건이다.

기존 앱의 화면 언어 요청 하나만으로 `hi-IN/hi`가 저장되어야 한다. 보정 전 불일치 계정의 새 통화에도 `locale=hi`와 힌디어 Voice가 실려야 한다. 설정 변경·보정 경합이 다른 계정이나 기존 세션을 수정하지 않아야 한다. 한국어·영어·일본어 회귀, 잘못된 입력, 재로그인, 게스트, 두 요청을 보내는 최신 앱을 검증한다.
