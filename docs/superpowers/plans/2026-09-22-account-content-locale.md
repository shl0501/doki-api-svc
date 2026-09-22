# Account Content Locale Implementation Plan

> **For agentic workers:** subagent-driven-development를 사용한다. 사용자가 계획과 구현, 기존 mimo 모델 위임 방식을 함께 승인했다. commit/push는 하지 않는다.

**Goal:** 계정 콘텐츠 언어를 저장하고 새 chat-svc run에 전달한다.

**Architecture:** 기존 Member에 기본 언어를 저장하고 독립 preferences PATCH와 MeResponse 조회로 노출한다. 공통 `_open_run`이 기존 run 재사용 이후 새 session body에만 저장값을 싣는다.

**Tech Stack:** FastAPI, Pydantic, SQLAlchemy async, Alembic, pytest, SQLite 및 disposable PostgreSQL.

**Spec:** `docs/superpowers/specs/2026-09-22-account-content-locale-design.md`

## Global Constraints

- 기본값 `ko`, 허용값 `ko | en | ja`다. NULL과 알 수 없는 언어를 거절한다.
- 저장 권한은 인증된 본인에게만 있으며 JWT·identity는 바꾸지 않는다.
- 새 대화에만 적용하고 기존 run·carryover·진행도는 유지한다.
- 새 session은 저장값 조회 성공 뒤 생성한다. 무언의 ko fallback을 넣지 않는다.
- 운영 DB·외부 서비스 호출·commit/push는 하지 않는다. 서브에이전트는 `opencode-go/mimo-v2.6-flash`, medium이다.

## Review Focus

1. 언어만 바꿀 때 onboarding 개인정보가 필요하지 않아야 한다.
2. 다른 계정이나 재로그인 세션에서 설정이 섞이거나 초기화되지 않아야 한다.
3. 기존 run은 설정 변경 뒤에도 그대로 재사용되어야 한다.
4. DB 조회 실패나 미제공 언어를 한국어 생성으로 숨기지 않아야 한다.
5. 기존 회원 migration 기본값과 새 회원의 DB default가 모두 작동해야 한다.

## Task 1: Account Preference Persistence

**Files:** `app/models/member/member.py`, `app/models/member/content_locale.py`, `app/api/schemas/member.py`, `app/api/routes/members.py`, `app/services/member/preferences.py`, `alembic/versions/089_member_content_locale.py`, `tests/routes/test_member_preferences.py`, `tests/migrations/test_member_content_locale_migration.py`, `tests/migrations/test_clean_rollout_chain.py`.

**Interfaces:** `Member.content_locale: str`; `ContentLocale = Literal["ko", "en", "ja"]`, `DEFAULT_CONTENT_LOCALE = "ko"`, `SUPPORTED_CONTENT_LOCALES = ("ko", "en", "ja")`를 `app/models/member/content_locale.py`에서 제공한다. GET/PATCH /members/me는 `content_locale`을 응답하고 새 preferences PATCH는 언어만 갱신한다.

- [x] 인증·유효성·영속성·계정 격리 테스트를 먼저 추가한다. 요청 예시는 `await client.patch('/api/v1/members/me/preferences', headers=auth, json={'content_locale':'en'})`이며 별도 요청의 GET이 `en`이어야 한다.
- [x] 모델은 `mapped_column(String(16), nullable=False, default='ko', server_default='ko')`와 허용값 CHECK로 저장한다. migration은 기존 행 backfill과 raw INSERT default를 제공한다.
- [x] preferences 요청은 `extra='forbid'`와 필수 ContentLocale 필드를 쓴다. 서비스는 본인 Member 조회→값 변경→commit→refresh로 저장하고 없는 회원은 None을 반환한다.
- [x] 기존 프로필 PATCH에서도 저장된 content_locale을 응답한다. 기존 필수 프로필 필드 규칙은 유지한다.
- [x] 회원 라우트 테스트와 disposable PostgreSQL migration 테스트를 실행한다.

## Task 2: New Session Locale Forwarding

**Files:** `app/services/character/chat_svc.py`, `tests/test_chat_svc_locale.py`, `tests/test_chat_stream_ledger.py`, 필요한 HTTP boundary 회귀 테스트.

**Interfaces:** `_content_locale_for(member_id: int) -> str`은 짧은 독립 DB 세션에서 저장값을 읽고 실패·부재·잘못된 값은 예외로 끝낸다. `_open_run`의 새 session body에 `locale`을 싣는다.

- [x] real member DB와 MockTransport를 써서 언어별 session payload, 기존 ACTIVE run 재사용 시 조회·POST 없음, 설정 변경 뒤 새 세션의 언어 갱신을 먼저 검사한다.
- [x] `_open_run`의 새 session 조립에 `locale = await _content_locale_for(member_id)`를 추가한다. 기존 run 반환은 이 호출보다 앞에 둔다.
- [x] upstream 409의 `LOCALE_NOT_AVAILABLE`만 공개 HTTP 409의 같은 code로 전달한다. 다른 업스트림 실패는 기존 오류 흐름을 유지한다. HTTPException을 포괄 catch로 삼키지 않는다.
- [x] 오류시 생성 요청 없음·SSE admission 정리·오프닝 오류를 검증하고 기존 session body 기대값을 locale 포함으로 갱신한다.

## Task 3: Documentation and Final Verification

**Files:** `docs/schema.sql`, `docs/erd.html`, `docs/api-spec.html`, 신규 locale ADR·raw 및 wiki index/log.

- [x] 위 계약과 migration 순서, 앱 UI가 별도임을 문서화한다. 이전 ERD의 누락 필드 전체를 재정비하지 않고 새 locale 항목을 범위에 맞게 추가한다.
- [x] `uv run pytest -q`와 `python scripts/llmwiki validate`, `python scripts/sync-agent-skills --check`를 실행한다. PG migration fixture는 disposable DB만 사용한다.
- [x] 최종 diff를 mimo 서브에이전트에 검토시키고 주요 지적을 수정·재검증한다.

## Verification Results

전체 테스트 691 passed, 35 skipped. 격리 PostgreSQL migration 테스트 41 passed. 최종 preferences 응답 계약 보정 후 관련 테스트 21 passed. LLMWiki 및 skill 동기화 검사 통과. 기존 문서 경고 두 건은 이번 변경과 무관하다. commit/push/배포는 하지 않았다.

## Main Integration — 2026-09-22

원격 main의 UI 언어 preferred_locale와 같은 preferences endpoint에서 별도 필드로 공존한다. 각 요청은 UI 또는 콘텐츠 언어 한 필드만 받는다. migration은 기존 088 다음 089_member_content_locale로, ADR은 0023으로 재배치했다. main에 추가된 durable 통화 session_request에도 언어를 고정하고 작업자의 언어 미제공 오류를 HTTP 409로 전달한다.
