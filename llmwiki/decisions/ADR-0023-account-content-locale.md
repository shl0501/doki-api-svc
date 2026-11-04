---
schema_version: "llmwiki-1.0"
id: "ADR-0023"
type: "decision"
title: "Unified Account Locale and New Session Pinning"
description: "Use nullable preferred_locale as the single account selection, derive legacy content fields, temporarily dual-write in Stage A, remove runtime dependencies in B and the column in C, and preserve existing session pins"
status: "draft"
owners:
  - "TBD"
tags:
  - "member"
  - "locale"
  - "chat-svc"
applies_to:
  - "app/models/member/account_locale.py"
  - "app/models/member/member.py"
  - "app/services/member/preferences.py"
  - "app/services/member/profile.py"
  - "app/api/routes/members.py"
  - "app/api/content_locale.py"
  - "app/services/character/voice_lookup.py"
  - "app/services/character/chat_svc.py"
  - "app/services/conversation/call_session.py"
  - "alembic/versions/125_content_locale_hi.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-10-13-unified-account-locale-prd-lld.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-07-hindi-locale.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-05-hindi-ui-locale.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-22-account-content-locale.md"
related_docs:
  - "ADR-0025-character-voice-language.md"
  - "ADR-0029-character-profile-card-and-content-locale.md"
  - "../../docs/runbooks/unified-account-locale.md"
  - "../../docs/superpowers/plans/2026-10-13-unified-account-locale.md"
  - "ADR-0020-conversation-progression-ownership.md"
  - "../raw/2026-09-22-account-content-locale.md"
verification: "corroborated"
created_at: "2026-09-22"
updated_at: "2026-11-04"
---

# Unified Account Locale and New Session Pinning

## 2026-10-13 Supersession

사용자가 승인한 `2026-10-13-prd.md`와 `2026-10-13-lld.md`가 이 ADR의 독립 UI/콘텐츠 설정 결정과 2026-10-12의 두 컬럼 영구 유지 계획을 대체한다. 원문 경로는 `/Users/johnhuh619/Documents/Codex/2026-10-12/new-chat/outputs/unified-account-locale/`이며 [승인 근거](../raw/2026-10-13-unified-account-locale-prd-lld.md)를 함께 보존한다.

Stage A에서는 전환 호환을 위해 두 컬럼을 임시로 읽고 함께 저장한다. 최종 상태는 nullable `member.preferred_locale` 하나이며, B의 전체 ORM/런타임 참조 제거 뒤 C의 별도 릴리스에서 `member.content_locale`과 CHECK를 제거한다. 이 문서는 별도 A 릴리스와 로컬 B preferred-only 구현, 별도 C contract migration 구현을 구분하며 배포·운영 보정·컬럼 삭제 완료를 주장하지 않는다. 기존 근거는 아래 Historical Decisions에 과거 결정으로 보존한다.

## Context

앱은 언어 선택 하나를 제공하지만 이전 서버는 화면과 콘텐츠 값을 독립 저장했다. 힌디어 화면 언어와 한국어 콘텐츠 언어가 엇갈린 계정의 새 통화가 한국어를 고정한 사례가 확인되었다. 최신 앱의 두 요청만으로는 이전 앱·부분 실패·동시 요청의 일관성을 보장할 수 없으므로 서버의 계정 선택을 하나로 통합한다. 설치된 특정 앱 버전이나 당시 요청 실패를 추정하지 않는다.

## Decision

- `preferred_locale`을 nullable 계정 선택으로 삼고 여섯 쌍을 명시적으로 변환한다. `ko-KR/ko`, `en-US/en`, `ja-JP/ja`, `hi-IN/hi`, `es-ES/es`, `zh-HK/yue`를 지원한다. 문자열 앞부분을 잘라 locale를 추론하지 않는다.
- 기존 `content_locale` API 요청·응답 필드는 호환 projection이다. content-only 요청도 preferred locale로 변환하여 같은 계정 선택을 저장한다. B/C에는 독립 회원 콘텐츠 값이 없다.
- 신규 회원·게스트와 기존 NULL/ko는 NULL을 유지한다. 서버 콘텐츠 기본값은 `ko`이며 GET의 preferred locale는 null이다. 기기 언어 초기 저장은 기존 앱 PATCH가 수행한다.
- 명시된 preferred locale이 우선한다. A의 NULL/en은 en-US, NULL/ja는 ja-JP, NULL/hi는 hi-IN으로 해석하고 조건부 도구로 이관한다. NULL/non-ko 이관 전 DROP은 거절한다.
- 기존 preferences endpoint는 content 또는 preferred 중 한 필드만 받는다. 두 필드·빈 body·null·추가 필드·지원 밖 값은 422이며 기존 응답 형태·401/404·계정 격리를 유지한다. GET·프로필 응답은 같은 해석의 두 언어 필드를 제공하고 읽기에서 저장하지 않는다.
- 일반 프로필 수정·소셜 로그인은 언어를 보존한다. JWT에는 언어를 넣지 않으며 새 로그인·다른 기기는 같은 계정 선택을 읽는다. 게스트의 기기별 화면 복원은 기존 앱 계약을 따른다.

## Stage A and Final Storage

`AccountLocale` frozen dataclass와 `content_locale_for`, `preferred_locale_for`, `preferred_locale_from_legacy`를 공통 변환으로 사용한다. `content_locale_for(None)`은 `ko`다. 지원 밖 값은 오류이며 회원 부재·DB 실패와 미선택을 혼동하지 않는다.

A의 `read_account_locale`는 같은 행의 preferred/content를 같은 SELECT로 읽고 legacy 해석을 적용한다. `update_account_locale`는 두 컬럼을 명시한 UPDATE 한 번과 커밋 한 번을 사용한다. ORM dirty tracking만으로 한 컬럼이 빠지게 하지 않는다. 응답의 `account_locale_for_member(Member)`도 같은 정책을 사용한다.

B는 ORM의 콘텐츠 컬럼 mapping과 CHECK metadata를 제거하며 preferred-only를 읽고 쓴다. DB의 deprecated 콘텐츠 default/NOT NULL은 C 전까지 남아 신규 INSERT를 허용한다. C는 B fleet gate 뒤 별도 migration으로 컬럼을 삭제한다. 콘텐츠 타입·저작 콘텐츠 locale·세션 locale·프로필 응답 필드·약관 언어는 회원 컬럼 삭제 대상이 아니다.

## Session and Query Boundaries

새 run·통화는 계정 언어를 읽고 같은 locale의 Voice UUID와 session locale를 고정한다. 언어 조회는 짧은 DB 세션으로 끝내고 외부 HTTP 중 DB 트랜잭션을 잡지 않는다. carryover와 durable `session_request`의 멱등 키, 응답 유실 복구는 저장된 요청을 사용한다.

**2026-10-21 개정 — 열린 run은 다음 진입 때 새 언어로 전환한다.** 이전 결정은 "기존 run의 locale·voiceId는 계정이 바뀌어도 유지"였다. 대표 신고("힌디어로 대화하다 나가서 한국어로 바꾸고 다시 들어오면 힌디어로 나온다", 특히 이어하기 영상통화)로 바꾼다. 대화방의 열린 run 재사용(`_open_run`)과 통화 run 확보(`ensure_run_for_call`, 이어하기 통화의 매 턴)는 run의 locale(통화는 `session_request.body.locale`, 그 밖은 run 스냅샷 `locale`)이 계정 콘텐츠 언어와 다르면 chat-svc `POST /v1/runs/{id}/locale`로 그 run을 같은 릴리스·같은 챕터의 새 언어 사본과 그 언어 Voice로 다시 pin한다. run을 닫지 않으므로 턴·호감도·관계 단계·정산 원장은 그대로이고, 이미 나간 대사와 첫 대사(turn 0)는 옛 언어로 남으며 다음 대사·음성부터 새 언어다. 전환이 되면 그 run에 묶인 통화의 `session_request.body`의 locale·voiceId도 실제 run과 맞춘다(묶인 뒤로는 신원 대조에만 쓰여 계약이 흔들리지 않는다).

chat-svc는 생성·평가가 끝나지 않은 run을 바꾸지 않는다(`409 RUN_LOCALE_SWITCH_BUSY`, 평가 입력 지문이 콘텐츠 version을 해시한다). api-svc는 `LOCALE_SWITCH_WAIT_SECONDS`(4초) 동안 0.5초 간격으로 다시 묻고, 그래도 안 되면 이번 진입은 기존 언어로 잇는다. 판정 계약·평가기 pin이 다른 사본(`LOCALE_SWITCH_INCOMPATIBLE`), 그 언어 사본 없음(`LOCALE_NOT_AVAILABLE`), 그 언어 Voice 없음·매핑 조회 실패, 계정 언어 조회 실패도 기존 언어로 잇고 경고 로그(`run_locale.kept`)만 남긴다. 어느 경우도 대화를 막지 않으며 다음 진입이 다시 시도한다. 배포 순서는 chat-svc(엔드포인트) → api-svc다. chat-svc가 먼저 없으면 404로 떨어져 기존 언어로 잇는다.

설정 변경과 새 세션 시작이 겹치면 세션이 조회한 커밋 값을 사용한다. 서로 다른 기기의 저장은 마지막 커밋이 계정 선택이 된다. 클릭 시각을 전역적으로 추정하는 선택 버전이나 잠금을 추가하지 않는다.

계정 DB 오류·회원 부재는 새 run/통화를 막는다. 다른 언어로 조용히 대체하지 않는다. Voice 행이 없으면 ADR-0025의 `409 VOICE_LANGUAGE_NOT_AVAILABLE`, 대화 콘텐츠가 없으면 기존 `LOCALE_NOT_AVAILABLE`을 전달한다. 기존 Voice 매핑 인프라 정책을 이 계정 변경으로 별도 확장하지 않는다.

**2026-10-29 개정 — 통화 시작이 대화 콘텐츠 언어도 먼저 본다.** `POST /conversations/{character_id}/calls`는 `chat_enabled` 캐릭터에 한해 Voice 검사와 함께 chat-svc 카탈로그 `GET /v1/characters/{characterUid}`의 `availableLocales`를 읽는다. 통화할 수 있는 언어는 Voice가 있고 대화 콘텐츠도 발행된 언어이며(`chat_svc.call_languages`), 계정 언어가 그 밖이면 통화 행을 만들기 전에 Voice가 없을 때와 같은 `409 {"code": "VOICE_LANGUAGE_NOT_AVAILABLE", "retryable": false, "locale", "available"}`로 거절한다. `available`은 통화할 수 있는 언어다. 사용자에게는 목소리가 없든 콘텐츠가 없든 이 언어로 통화할 수 없다는 한 가지이므로 코드도 하나이고, 앱은 기존 안내와 언어 바꾸기를 그대로 쓴다. `GET /characters/{character_id}`는 같은 목록을 `call_locales`로 주어 앱이 통화 화면에 들어가기 전에 막게 한다(`chat_enabled`가 아니면 null). chat-svc 발행 게이트(`locale_membership_gaps`)가 캐릭터의 언어 집합과 그 캐릭터 모든 챕터의 언어 집합을 같게 맞추므로 캐릭터 단위 목록 하나로 판정한다. 카탈로그를 못 읽으면 통화를 열고, 세션 워커가 chat-svc의 4xx 거절을 받아 그 통화를 정산 없이 닫는다(PR #211). 근거는 dev에서 스페인어 Voice만 있고 스페인어 챕터가 없는 캐릭터 셋의 통화 9개가 세션 열기 409를 끝없이 되풀이한 일이다.

프로필·탐색의 명시적인 `?locale=`는 해당 조회만 바꾸고 계정에 저장하지 않는다. 명시 query가 없으면 공통 계정 언어를 사용하며 비회원과 기존 공개 회원 부재의 `ko` 기본값을 유지한다. ADR-0029의 번역 누락 한국어 폴백과 통화 언어 미제공 오류는 서로 다른 계약이다.

## Data and Deployment Gates

전체 A writer 교체 뒤 dry-run 후보·명시 expected-count·환경·0600 백업을 확인해 조건부 배치 보정한다. ID와 당시 두 값이 같은 행만 NULL-safe UPDATE하고, 백업 기록의 디스크 반영 뒤 커밋한다. 경합 행을 재점검해 후보 0을 확인하며 NULL/ko는 제외한다. B 이후 이 쌍 보정 도구를 반복 실행하지 않는다.

`deploy/roles.yaml`은 migration을 서비스 교체보다 먼저 실행하므로 A/B artifact에는 DROP을 넣지 않는다. C 전 모든 API·worker·batch·admin·seed와 활성 task definition, 예약/수동 job, 자동 rollback·scale-out image의 실제 digest가 B 이상이어야 한다. ORM의 암묵 전체 Member SELECT와 삭제 후 실제 PostgreSQL 동작을 검증한다.

DROP 이후 복구는 B 이상 이미지 또는 현재 preferred locale로 콘텐츠 컬럼을 projection한 schema downgrade 뒤 A 실행 순서다. 백업의 과거 preferred 값을 자동 reverse overwrite하지 않는다. 언어 값 비교만으로 사용자의 중간 재선택을 알 수 없으므로 현재 계정 선택을 보존한다. 세부 gate는 [runbook](../../docs/runbooks/unified-account-locale.md)을 따른다.

## Verification Scope

매핑·legacy 정책·기존 앱/게스트 API·계정 격리·초기 기기 언어·동시 커밋·조건부 경합·새 Voice/session·기존 복구·명시 query를 PRD R-01~R-11에 대응한다. 실제 PostgreSQL 동시성, C upgrade/downgrade, 전체 실제 fleet digest는 별도 증거가 필요하다. 테스트 skip이나 mock을 해당 gate 통과로 기록하지 않는다.

R-12의 Hindi 서비스 완료는 발행된 hi 콘텐츠·실제 Hindi Voice·활성 캐릭터 매핑과 새 영상통화의 실제 채팅/음성을 확인해야 한다. 구조 전환, 제작 코드 존재, 임시 UUID가 이를 대신하지 않는다. 이번 문서에는 운영 배포·Hindi 성공 증거가 없다.

## Historical Decisions

아래는 2026-09-22~2026-10-07의 원래 결정이다. UI/콘텐츠 독립 저장과 예전 rollout 지침은 위 Supersession으로 대체되었다. 기존 migration 이력·Voice 제공 계약·세션 고정·힌디어 콘텐츠 자료는 역사적 근거로 보존하며 현재 구현 지침으로 사용하지 않는다.

### Context

사용자는 콘텐츠 언어를 계정별로 기억하고 다음 대화에 적용하기로 했다. 앱 UI 언어와 사용자 입력 언어는 별개이며, 기기 언어·IP로 콘텐츠 언어를 자동 확정하지 않는다.

### Decision

- `member.content_locale`은 `ko | en | ja | hi` 중 하나이며 기본값은 `ko`다. 기존 회원·게스트와 신규 회원 모두 같은 기본값을 갖는다.
- `GET /api/v1/members/me` 응답에 `content_locale`을 싣는다. JWT에는 넣지 않고 DB에서 읽으므로 다른 기기나 새 로그인에서도 계정 설정을 사용한다.
- 인증된 본인은 `PATCH /api/v1/members/me/preferences`에 `{"content_locale":"en"}`을 보내 설정한다. 응답은 같은 형태이며 잘못된 값·누락·null·다른 필드는 422다. 닉네임·생년월일·성별을 다시 받는 기존 프로필 수정과 분리한다.
- 계정 선호와 캐릭터별 제공 여부는 다르다. `ja`도 저장할 수 있지만 콘텐츠가 없으면 새 대화 요청은 `409 LOCALE_NOT_AVAILABLE`로 실패한다. chat-svc의 해당 오류를 공개 API의 `detail.code`와 `detail.locale`로 전달한다.
- `_open_run`은 기존 사용 가능한 run을 먼저 재사용한다. 새 run을 만들 때만 계정 설정을 별도 짧은 DB 세션으로 읽고 chat-svc session body의 `locale`로 보낸다. HTTP 요청 전에 DB 세션을 반환한다.
- 설정 조회 실패나 회원 부재는 신규 생성을 막는다. 한국어 자동 대체를 하지 않는다. 언어를 바꿔도 이미 고정한 run·carryover·관계·진행도는 수정하지 않는다.

### Concurrent Changes

설정 변경과 새 대화 생성이 겹치면 생성 직전에 읽은 커밋된 값을 사용한다. 그 뒤의 설정 변경이 이미 생성 중이거나 시작한 대화의 언어를 바꾸지는 않는다. 별도의 사용자 전역 잠금은 추가하지 않는다.

### Storage and Rollout

`089_member_content_locale`은 `088_stage_intro_panels` 다음 migration이며 NOT NULL·server default·허용값 CHECK를 추가한다. downgrade는 새 설정 컬럼을 제거하므로 선호 언어가 소실된다. 운영에서는 chat-svc locale 지원 → api-svc migrate → api-svc serve 순서를 따른다. 앱 UI는 별도 구현이다.

### Verification

계정별 저장·새 요청 조회·프로필 갱신 보존과 잘못된 입력을 검사한다. session body 전달, 기존 run 유지, 설정 조회 실패시 무생성, 미제공 언어 409와 SSE admission 반환을 테스트한다. 실제 migration은 disposable PostgreSQL에서 backfill·새 행 기본값·제약을 검증한다.

#### Main Integration

기존 preferred_locale은 UI 언어이며 `ko-KR | en-US | ja-JP | hi-IN`를 허용한다. 같은 preferences endpoint에서 content_locale 또는 preferred_locale 중 한 필드만 받아 각각 저장한다. 일반 대화는 새 session 요청에, 통화는 최초 durable session_request에 콘텐츠 언어를 고정한다. 저장된 통화 요청과 기존 run은 이후 설정 변경으로 다시 쓰지 않는다. 통화 생성 작업자의 LOCALE_NOT_AVAILABLE도 관찰 요청에 409로 전달한다.

#### Hindi UI Support

2026-10-05 요청은 기존 영어·일본어와 같은 화면 번역 추가다. 웹·iOS·Android의 화면 언어 `hi-IN`을 계정에 저장한다. `114_member_preferred_locale_hi`는 UI 언어 CHECK만 확장하며 `content_locale`과 기존 run·Voice 선택은 바꾸지 않는다. 힌디어 UI 선호가 있는 동안 114의 downgrade는 거절해 데이터 손실을 막는다.

힌디어 법적 문서 8종은 `hi-IN/GLOBAL`로 준비하고 게시 스크립트의 `--locale hi-IN`으로 해당 언어만 동결한다. 다른 언어의 불변 파일과 한국어 레거시 약관 retirement는 이 작업으로 바꾸지 않는다. 배포는 API migration과 힌디어 약관 seed load 후 클라이언트 순서다. 운영에 요청한 언어의 문서가 없으면 기존 클라이언트 계약대로 다른 언어 문서로 동의를 완료하지 않는다.

이 UI 작업에서는 콘텐츠와 음성의 힌디어 제공까지 확장하지 않았다. 화면 언어를 보고 콘텐츠 언어나 Voice를 임의로 바꾸지 않는 규칙은 유지한다.

#### Hindi Content Support

2026-10-07 사용자는 콘텐츠 언어 `hi`와 UI 선호 언어 `hi-IN`을 기존 언어와 동일하게 지원하도록 요청했다. 최신 main의 114와 UI 허용 목록을 재사용하고 콘텐츠 언어만 확장한다. UI 언어와 콘텐츠 언어는 독립적이므로 `hi-IN`을 골라도 콘텐츠 언어가 자동으로 바뀌지 않는다.

`125_content_locale_hi`는 `124_web_free_limits` 다음에서 회원, 프로필 카드, 인트로 패널의 콘텐츠 언어 CHECK를 확장한다. 기존 migration, 회원 설정, 기본값 `ko`, UI 기본값 NULL을 보존한다. downgrade는 어느 표든 힌디어 설정이나 콘텐츠가 남아 있으면 제약을 바꾸기 전에 거절한다. 명시적으로 이관한 뒤에만 이전 허용값으로 돌아갈 수 있다. UI 언어 `hi-IN`은 이전 124에서도 유효하므로 125를 되돌려도 보존한다.

통화 요청 검증은 기존 공용 `SUPPORTED_CONTENT_LOCALES`를 그대로 사용한다. 저장된 `version=1`과 `locale`이 없는 예전 요청을 유지하며, 응답 유실 이후에는 계정 언어와 Voice 매핑이 바뀌어도 저장한 `locale`·`voiceId`·멱등 키로 복구한다. 언어별 Voice가 없으면 ADR-0025의 `409 VOICE_LANGUAGE_NOT_AVAILABLE`을 반환한다.

롤아웃 전에 chat-svc의 힌디어 콘텐츠와 캐릭터별 힌디어 Voice 매핑을 준비하고 api-svc migrate → serve 순서로 적용한다. 프로필과 인트로의 번역 누락은 ADR-0029의 기존 한국어 폴백을 유지한다. 검증 근거는 `tests/routes/test_member_preferences.py`, `tests/test_chat_svc_locale.py`, `tests/services/test_voice_lookup.py`, `tests/services/test_call_session.py`, `tests/migrations/test_member_content_locale_hi_migration.py`다.

#### Hong Kong Cantonese Support

2026-11-03 사용자는 홍콩 사용자용으로 계정 언어 `zh-HK` 와 콘텐츠 언어 `yue` 를 열도록 요청했다. `zh-HK` 는 `yue` 로 명시적으로 변환한다. `yue` 는 chat-svc 콘텐츠 언어·voice-svc Voice 언어와 같은 토큰이다.

`176_locale_zh_hk` 는 `175_shorts_play_first_on` 다음에서 회원 UI 언어 CHECK 와 프로필 카드·인트로 패널의 콘텐츠 언어 CHECK 를 함께 넓히고, 특별행동 탭 이름에 광둥어를 더한다. downgrade 는 `zh-HK` 설정이나 `yue` 콘텐츠가 남아 있으면 제약을 바꾸기 전에 거절한다.

광둥어 약관은 법무 검토 전이라 아직 없다. 지원하는 비한국어 계정 언어의 약관이 없으면 한국어 KR 보다 영어 GLOBAL 문서를 먼저 돌려준다. 지원하지 않는 언어는 기존대로 한국어 KR 로 떨어진다. 롤아웃 순서는 chat-svc yue 지원 배포 → api-svc migrate → serve 다. 근거는 `tests/routes/test_terms.py`, `tests/routes/test_members_me.py`, `tests/migrations/test_locale_zh_hk_migration.py` 다.
