# Backend API Server Consolidation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `backend-deprecated`를 유일한 `api-svc` 소스와 배포 저장소로 유지하면서 `api-server/dev@953a081`의 최신 스트림·오프닝·챕터·UID 기능을 빠짐없이 이식하고, 기존 백엔드 기능을 보존한 통합본을 빈 API DB에 재구축하여 dev 전체 서비스를 다시 배포한다.

**Architecture:** `backend-deprecated@8843d64`를 기준선으로 사용하고 `api-server/dev@953a081`은 읽기 전용 공여 코드로만 사용한다. API는 인증·공개 API·플랫폼 대화 원장·통화 오케스트레이션을 계속 소유하고, `chat-svc`는 대화 생성·journey·관계 판정·`/finalize`의 정본으로 남는다. `voice-svc`와 `streaming-gateway`는 독립 서비스로 유지하며, API DB만 초기화한 뒤 Alembic `001`부터 새 단일 head `039_character_uid`까지 적용하고 통합 seed를 다시 적재한다.

**Tech Stack:** Python 3.12, FastAPI, Pydantic v2, HTTPX async streaming, SQLAlchemy 2 asyncio, Alembic, PostgreSQL 16, SQLite/aiosqlite unit tests, pytest, Docker, GitHub Actions, AWS ECS·ECR·SSM, Bash, yq, jq.

**Spec:** `docs/superpowers/specs/2026-08-30-backend-api-server-consolidation-design.md`

## Global Constraints

- 최종 코드와 CI, Docker 이미지의 정본은 `/Users/johnhuh619/projects/backend-deprecated`로 유지한다.
- `/Users/johnhuh619/projects/api-server`의 `dev@953a081`은 비교와 선택 이식에만 사용하고, 해당 저장소의 기존 미추적 계획 파일을 수정하거나 커밋하지 않는다.
- 관련 없는 Git 이력을 병합하지 않고 `backend2` 디렉터리를 통째로 복사하지 않는다.
- 기준 저장소의 회원 탈퇴, 푸시 토큰, trace, 개발 로그, event log, `call_enabled`, `character_stage`, 단계별 미디어, 로컬 LLM·TTS, 통화 시작·종료, `/finalize`, stage·affinity 정산 기능을 제거하지 않는다.
- 최종 공개 API는 기준 저장소의 모든 경로와 공여 저장소의 오프닝·챕터 경로 세 개를 합친 정확한 합집합이어야 한다.
- `POST /api/v1/conversations/{character_ref}/messages:stream`의 기존 요청·응답·SSE 바이트 계약과 `X-Chat-Turn-Id`를 유지한다.
- 일반 메시지의 성공한 `output_ready`만 `chat_svc.schedule_finalize()`를 예약하고, 오프닝은 정산을 예약하지 않는다.
- 통화 시작은 `chat_svc.reset_for_new_call()`만 동기 호출하며 `ensure_run()`을 기다리지 않는다.
- `character_stage`와 `character_chapter`는 각각 제품 관계 단계 콘텐츠와 `chat-svc` 카탈로그 사본을 소유하며 서로 대체하지 않는다.
- 다른 서비스 DB에 외래키를 만들지 않고, 이번 재구축에서 초기화하는 DB는 API DB 하나로 제한한다.
- 기존 테스트 DB 행은 보존하지 않으며, 운영 데이터 마이그레이션·이중 쓰기·무중단 전환은 구현하지 않는다.
- Alembic 기존 revision `001`부터 `035_character_handle_slug`까지는 수정하지 않고, `036`부터 `039`까지 한 줄의 새 체인을 추가한다.
- 공여 저장소의 `031_pdf_five_character_ledger` 데이터 마이그레이션은 복사하지 않고, 필요한 기준 데이터는 통합 seed 번들에 반영한다.
- 비밀값은 화면, 테스트 출력, Git diff, 로그에 노출하지 않고 환경 파일 검증은 키 이름과 누락 여부만 다룬다.
- `.env`, `deployments`, `backend-deprecated`는 서로 다른 Git 저장소이므로 각 저장소에서 별도 브랜치와 별도 커밋을 사용한다.
- `relationship-quest-chat`, `voice-service`, `streaming-gateway`, `frontend`, `backoffice`, `infra`는 이번 구현에서 읽기와 검증만 수행하고 코드 변경은 하지 않는다.
- 모든 기능 변경은 실패하는 테스트를 먼저 추가한 뒤 최소 구현으로 통과시키고, 각 작업의 집중 테스트와 기존 회귀 테스트를 함께 실행한다.
- 구현 시작 시 `superpowers:using-git-worktrees`를 사용하여 기준 저장소의 현재 작업 공간과 분리된 `codex/` 브랜치 작업 공간을 만든다.
- 작업 완료를 주장하기 전에 `superpowers:verification-before-completion`을 사용하여 실제 명령 출력으로 검증한다.

## Repository and Release Baselines

| 역할 | 로컬 경로 | 기준 브랜치·커밋 | 변경 정책 |
|---|---|---|---|
| 생존 API 저장소 | `/Users/johnhuh619/projects/backend-deprecated` | `main@8843d64` | Tasks 1부터 12까지를 구현한다. |
| 공여 API 저장소 | `/Users/johnhuh619/projects/api-server` | `dev@953a081` | 읽기 전용으로 사용한다. |
| 환경 저장소 | `/Users/johnhuh619/projects/.env` | `main` | Task 13만 별도 커밋한다. |
| 배포 저장소 | `/Users/johnhuh619/projects/deployments` | `origin/main@b99c897` | 현재 checkout `codex/chat-worker-boundaries`를 건드리지 않고 Task 14용 별도 worktree에서 커밋한다. |
| 서비스 참조 저장소 | 나머지 workspace root | 현재 checkout | 계약 확인과 smoke test만 수행한다. |

`backend-deprecated`의 기능 브랜치는 최종 검증 전까지 `main`에 머지하지 않는다. `main` 푸시는 CI 성공 후 ECR 이미지를 발행하고 `deployments` 저장소의 dev manifest를 자동 갱신하므로, Task 13과 Task 14를 먼저 반영하고 Task 15의 서비스 중단 게이트를 통과한 뒤 백엔드 기능 브랜치를 마지막으로 머지한다.

## Dependency Graph

```text
Task 1: 기존 API 표면 고정
   |
Task 2: 036 attempt 스키마
   |
Task 3: attempt 기반 메시지 스트림 상태 기계
   |
Task 4: 037 operation 스키마와 원장 정체성
   |
Task 5: 오프닝 프로토콜·영속화
   |
Task 6: 오프닝 공개 라우트·복구·finalize 합성
   |
Task 7: 038 chapter 테이블
   |
Task 8: 039 character/chapter UID와 슬롯
   |
Task 9: 카탈로그 동기화와 관리자·공개 API
   |
Task 10: 가시성·레거시 기능·최종 API 합집합
   |
Task 11: 통합 seed와 빈 DB 왕복
   |
Task 12: 문서·CI·전체 백엔드 검증
   |
   +-----------------------+
   |                       |
Task 13: .env 경로      Task 14: 배포 사전검사·seed
   |                       |
   +-----------+-----------+
               |
Task 15: dev 콜드 재구축과 서비스 smoke test
```

Tasks 2부터 12까지는 공통 스트림·모델·라우트 파일을 순차적으로 수정하므로 한 작업 공간에서 순서대로 수행한다. Tasks 13과 14는 별도 저장소에서 독립적으로 수행할 수 있지만, 두 결과를 각 저장소의 `main`에 반영한 뒤에만 Task 15를 시작한다.

---

### Task 1: Preserve the Existing API Surface Before Porting

**Repository:** `/Users/johnhuh619/projects/backend-deprecated`.

**Files:**

- Create: `tests/test_api_surface_contract.py`.

**Interfaces:**

- 이 작업은 현재 OpenAPI 경로를 하위 호환성 계약으로 고정한다.
- 이후 작업은 경로를 추가할 수 있지만 `LEGACY_API_SURFACE`의 항목을 제거하거나 method를 바꿀 수 없다.

- [ ] **Step 1: 현재 경로를 하드코딩한 실패 방지 테스트를 작성한다.**

```python
from app.main import app


HTTP_METHODS = {"get", "post", "put", "patch", "delete", "options", "head"}

LEGACY_METHODS_BY_PATH = {
    "/api/v1/admin/characters": {"GET", "POST"},
    "/api/v1/admin/characters/{character_id}": {"PATCH"},
    "/api/v1/admin/characters/{character_id}/actions": {"GET", "POST"},
    "/api/v1/admin/characters/{character_id}/actions/{asset_id}": {"DELETE"},
    "/api/v1/admin/characters/{character_id}/clips": {"GET", "POST"},
    "/api/v1/admin/characters/{character_id}/clips/{clip_key}": {"DELETE"},
    "/api/v1/admin/characters/{character_id}/clips/{clip_key}/reverse": {"POST"},
    "/api/v1/admin/characters/{character_id}/gallery": {"POST"},
    "/api/v1/admin/characters/{character_id}/gallery/{gallery_id}": {"DELETE"},
    "/api/v1/admin/characters/{character_id}/media": {"GET", "POST"},
    "/api/v1/admin/characters/{character_id}/media/{asset_id}": {"DELETE", "PATCH"},
    "/api/v1/admin/characters/{character_id}/photos": {"GET", "POST"},
    "/api/v1/admin/characters/{character_id}/photos/{photo_key}": {"DELETE"},
    "/api/v1/admin/characters/{character_id}/shorts": {"POST"},
    "/api/v1/admin/db/schema": {"GET"},
    "/api/v1/admin/db/tables": {"GET"},
    "/api/v1/admin/db/tables/{name}": {"GET"},
    "/api/v1/admin/login": {"POST"},
    "/api/v1/admin/media/{media_id}/original": {"POST"},
    "/api/v1/admin/media/{media_id}/thumbnail": {"POST"},
    "/api/v1/admin/media/{media_id}/variant": {"POST"},
    "/api/v1/auth/apple": {"POST"},
    "/api/v1/auth/google": {"POST"},
    "/api/v1/auth/guest": {"POST"},
    "/api/v1/auth/kakao": {"POST"},
    "/api/v1/auth/refresh": {"POST"},
    "/api/v1/calls/{call_id}/end": {"POST"},
    "/api/v1/characters": {"GET"},
    "/api/v1/characters/search": {"GET"},
    "/api/v1/characters/{character_id}": {"GET"},
    "/api/v1/characters/{character_id}/actions": {"GET"},
    "/api/v1/characters/{character_id}/call-clips": {"GET"},
    "/api/v1/characters/{character_id}/call-videos": {"GET"},
    "/api/v1/characters/{character_id}/follow": {"DELETE", "POST"},
    "/api/v1/characters/{character_id}/followup-clip": {"POST"},
    "/api/v1/characters/{character_id}/gallery": {"GET"},
    "/api/v1/characters/{character_id}/photos": {"GET"},
    "/api/v1/characters/{character_id}/photos/{photo_id}/unlock": {"POST"},
    "/api/v1/characters/{character_id}/special-clips": {"GET"},
    "/api/v1/conversations": {"GET"},
    "/api/v1/conversations/{character_id}/calls": {"POST"},
    "/api/v1/conversations/{character_id}/messages": {"GET"},
    "/api/v1/conversations/{character_ref}/messages": {"POST"},
    "/api/v1/conversations/{character_ref}/messages:stream": {"POST"},
    "/api/v1/conversations/{character_ref}/turns/{turn_id}/events": {"GET"},
    "/api/v1/credits/packages": {"GET"},
    "/api/v1/dev/ai-log": {"GET"},
    "/api/v1/dev/ai-log/page": {"GET"},
    "/api/v1/dev/chat/runs/{run_id}/events": {"GET"},
    "/api/v1/dev/chat/runs/{run_id}/messages:stream": {"POST"},
    "/api/v1/dev/clip-usage": {"GET"},
    "/api/v1/dev/clip-usage.json": {"GET"},
    "/api/v1/explore": {"GET"},
    "/api/v1/explore/{character_id}/swipe": {"POST"},
    "/api/v1/gallery/{gallery_id}/like": {"DELETE", "POST"},
    "/api/v1/me/push-token": {"DELETE", "POST"},
    "/api/v1/members/me": {"DELETE", "GET"},
    "/api/v1/members/me/credits": {"GET"},
    "/api/v1/members/me/following": {"GET"},
    "/api/v1/members/me/likes/gallery": {"GET"},
    "/api/v1/members/me/likes/shorts": {"GET"},
    "/api/v1/members/me/payments": {"GET"},
    "/api/v1/shorts": {"GET"},
    "/api/v1/shorts/{shorts_id}/like": {"DELETE", "POST"},
    "/api/v1/trace": {"POST"},
    "/health": {"GET"},
    "/health3": {"GET"},
}


def _surface() -> dict[str, set[str]]:
    return {
        path: {
            method.upper()
            for method in item
            if method.lower() in HTTP_METHODS
        }
        for path, item in app.openapi()["paths"].items()
    }


def test_every_legacy_route_and_method_remains_available():
    current = _surface()
    for path, methods in LEGACY_METHODS_BY_PATH.items():
        assert path in current
        assert methods <= current[path]
```

- [ ] **Step 2: 집중 테스트를 실행하고 기준선에서 통과함을 확인한다.**

Run: `uv run pytest -q tests/test_api_surface_contract.py`.

Expected: 현재 `backend-deprecated@8843d64`에서 테스트 하나가 통과한다.

- [ ] **Step 3: 삭제·푸시·관측성·통화 계약의 기존 테스트를 함께 실행한다.**

Run: `uv run pytest -q tests/routes/test_members_me.py tests/services/test_push_token.py tests/services/test_push_send.py tests/routes/test_call_videos.py tests/test_logging_config.py`.

Expected: 모든 테스트가 통과한다.

- [ ] **Step 4: API 표면 계약만 커밋한다.**

```bash
git add tests/test_api_surface_contract.py
git commit -m "test: lock legacy api surface before consolidation"
```

---

### Task 2: Add Revision 036 and Attempt Metadata to the Stream Ledger

**Repository:** `/Users/johnhuh619/projects/backend-deprecated`.

**Donor references:**

- `/Users/johnhuh619/projects/api-server/backend2/alembic/versions/032_chat_stream_attempt.py`.
- `/Users/johnhuh619/projects/api-server/backend2/tests/test_chat_stream_attempt_migration.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/models/chatting/chat_stream_turn.py`.

**Files:**

- Create: `alembic/versions/036_chat_stream_attempt.py`.
- Create: `tests/migrations/__init__.py`.
- Create: `tests/migrations/conftest.py`.
- Create: `tests/migrations/test_chat_stream_attempt_migration.py`.
- Modify: `app/models/chatting/chat_stream_turn.py`.
- Modify: `app/services/chat_stream/types.py`.
- Modify: `tests/test_chat_stream_ledger.py`.

**Interfaces:**

- 이 작업은 `GenerationExecutionMode.WORKER|INLINE`을 정의한다.
- `ChatStreamTurn`은 `generation_attempt`, `execution_mode`, `failure_code`, `failure_retryable`을 저장한다.
- revision은 정확히 `036_chat_stream_attempt`, parent는 정확히 `035_character_handle_slug`가 된다.

- [ ] **Step 1: 일회용 PostgreSQL migration fixture를 작성한다.**

`tests/migrations/conftest.py`는 `MIGRATION_TEST_DATABASE_URL`이 없으면 명시적으로 skip하고, 값이 있으면 UUID가 붙은 임시 DB를 생성한다. `Path(__file__).parents[2]`를 Alembic root로 사용하고, 각 테스트 종료 시 생성된 임시 DB만 `WITH (FORCE)` 옵션으로 삭제한다. 공여 저장소의 `test_pdf_character_migration.py`에서 `_alembic_config`, `_upgrade`, `_downgrade`, `_rows` 구조만 이식하고 PDF 캐릭터 데이터 가정은 가져오지 않는다.

- [ ] **Step 2: 035에서 036으로 올리고 내리는 실패 테스트를 작성한다.**

테스트는 035 상태에서 `voice`, `character`, `member`, `member_character`, `chatting_room`, `chat_stream_turn`의 최소 행을 직접 만든 뒤 다음을 검증한다.

```python
assert migration["revision"] == "036_chat_stream_attempt"
assert migration["down_revision"] == "035_character_handle_slug"
assert set(columns) == {
    "generation_attempt",
    "execution_mode",
    "failure_code",
    "failure_retryable",
}
assert row == {
    "generation_attempt": 0,
    "execution_mode": None,
    "failure_code": None,
    "failure_retryable": None,
}
```

제약조건 `ck_chat_stream_turn_generation_attempt`, `ck_chat_stream_turn_execution_mode`, `ck_chat_stream_turn_failure_pair`과 인덱스 `ix_chat_stream_turn_unfinished_mode`도 정확한 이름으로 검증한다.

- [ ] **Step 3: migration 테스트가 새 revision 부재로 실패함을 확인한다.**

Run: `MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres uv run pytest -q tests/migrations/test_chat_stream_attempt_migration.py`.

Expected: `036_chat_stream_attempt.py`가 없어서 실패한다.

- [ ] **Step 4: revision 036을 공여 revision의 의미와 동일하게 작성한다.**

```python
revision = "036_chat_stream_attempt"
down_revision = "035_character_handle_slug"

op.add_column(
    "chat_stream_turn",
    sa.Column("generation_attempt", sa.Integer(), nullable=False, server_default="0"),
)
op.add_column(
    "chat_stream_turn",
    sa.Column("execution_mode", sa.String(length=16), nullable=True),
)
op.add_column(
    "chat_stream_turn",
    sa.Column("failure_code", sa.String(length=64), nullable=True),
)
op.add_column(
    "chat_stream_turn",
    sa.Column("failure_retryable", sa.Boolean(), nullable=True),
)
```

`generation_attempt >= 0`, `execution_mode IS NULL OR execution_mode IN ('worker','inline')`, 실패 코드와 retryable의 동시 NULL·동시 non-NULL 제약을 추가하고, `(execution_mode, status, created_at, id)` 순서의 인덱스를 만든다. downgrade는 인덱스, 제약조건, 컬럼의 역순으로 제거한다.

- [ ] **Step 5: ORM과 enum 실패 테스트를 추가한다.**

```python
class GenerationExecutionMode(StrEnum):
    WORKER = "worker"
    INLINE = "inline"
```

테스트는 ORM 컬럼의 type, nullable, default와 세 제약조건, 새 인덱스의 컬럼 순서를 검증한다.

- [ ] **Step 6: ORM 모델에 네 컬럼과 제약조건을 추가한다.**

기존 unique·status 제약과 인덱스를 그대로 두고 공여 모델의 네 필드만 합성한다. `generation_attempt`의 Python default와 server default는 모두 `0`으로 맞추고, 실행 모드는 `GenerationExecutionMode | None`으로 선언한다.

- [ ] **Step 7: migration과 ORM 집중 테스트를 통과시킨다.**

Run: `MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres uv run pytest -q tests/migrations/test_chat_stream_attempt_migration.py tests/test_chat_stream_ledger.py`.

Expected: 036 upgrade·downgrade와 기존 원장 테스트가 모두 통과한다.

- [ ] **Step 8: revision 036과 모델 변경을 커밋한다.**

```bash
git add alembic/versions/036_chat_stream_attempt.py \
  app/models/chatting/chat_stream_turn.py app/services/chat_stream/types.py \
  tests/migrations tests/test_chat_stream_ledger.py
git commit -m "feat: add chat stream attempt ledger"
```

---

### Task 3: Port the Attempt-Aware Message Stream State Machine

**Repository:** `/Users/johnhuh619/projects/backend-deprecated`.

**Donor references:**

- `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/ledger.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/persistence.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/recovery.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/sse.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/upstream.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/api/routes/conversation_stream.py`.
- 같은 공여 저장소의 `test_chat_stream_ledger.py`, `test_chat_stream_persistence.py`, `test_chat_stream_recovery.py`, `test_chat_stream_sse.py`, `test_chat_stream_upstream.py`, `test_conversation_stream_api.py`, `test_conversation_stream_integration.py`.

**Files:**

- Modify: `app/services/chat_stream/types.py`.
- Modify: `app/services/chat_stream/ledger.py`.
- Modify: `app/services/chat_stream/persistence.py`.
- Modify: `app/services/chat_stream/recovery.py`.
- Modify: `app/services/chat_stream/sse.py`.
- Modify: `app/services/chat_stream/upstream.py`.
- Modify: `app/api/routes/conversation_stream.py`.
- Modify: `tests/test_chat_stream_ledger.py`.
- Modify: `tests/test_chat_stream_persistence.py`.
- Modify: `tests/test_chat_stream_recovery.py`.
- Modify: `tests/test_chat_stream_sse.py`.
- Modify: `tests/test_chat_stream_upstream.py`.
- Modify: `tests/test_conversation_stream_api.py`.
- Modify: `tests/test_conversation_stream_integration.py`.

**Interfaces:**

- `ChatStreamLedger`는 `record_accepted`, `record_terminal_failure`, `unfinished_worker`와 잘못된 전이를 나타내는 `InvalidLedgerTransition`을 제공한다.
- `normalize_public_frame()`은 upstream의 private 필드를 제거하고 accepted·terminal 계약을 검증한 canonical SSE bytes를 만든다.
- `normalize_upstream_error()`와 `public_error_response()`는 신뢰된 오류만 보존하고 나머지를 안전한 502·503 응답으로 정규화한다.
- 복구는 저장된 attempt와 execution mode를 사용하며 worker attempt만 재구독한다.

- [ ] **Step 1: 공여 테스트에서 attempt 전용 사례를 현재 테스트 파일에 병합한다.**

최소 검증 범위는 다음과 같다.

- 첫 accepted가 attempt를 1로 만들고 generation job ID와 execution mode를 저장하는지 검증한다.
- retryable failure 뒤 재시도가 attempt를 2로 올리며 이전 failure metadata를 지우는지 검증한다.
- non-retryable failure와 잘못된 attempt 감소가 거부되는지 검증한다.
- worker 미완료 턴만 startup recovery 대상으로 조회하는지 검증한다.
- upstream `accepted`보다 terminal이 먼저 오거나 generation job ID가 바뀌면 protocol error가 되는지 검증한다.
- 신뢰되지 않은 upstream body, URL, 토큰, 사용자 메시지가 공개 응답과 로그에 노출되지 않는지 검증한다.

- [ ] **Step 2: 새 테스트가 기존 단순 상태 기계에서 실패함을 확인한다.**

Run: `uv run pytest -q tests/test_chat_stream_ledger.py tests/test_chat_stream_persistence.py tests/test_chat_stream_recovery.py tests/test_chat_stream_sse.py tests/test_chat_stream_upstream.py`.

Expected: `InvalidLedgerTransition`, accepted metadata 영속화, 정규화 함수가 없어서 실패한다.

- [ ] **Step 3: 공여 상태 타입을 이식한다.**

`NormalizedStreamFrame`, `RelayContractState`, `UpstreamProtocolError`를 공여 파일과 같은 필드 타입으로 추가한다. 현재 `ParsedSSEFrame.event_id_valid` 필드는 기준 저장소 보강 사항이므로 제거하지 않고 공여 타입과 합성한다. Route-local `_RelayState`도 공여 필드에 기준 저장소의 `run_id: str | None`를 추가한 합성 타입으로 유지하고 `_relay_state_for()`가 `_TurnBinding.run_id`를 복사하게 한다.

- [ ] **Step 4: 원장의 허용 전이를 이식한다.**

`lookup`, `admit`, `bind_run`, `delete_unbound`, `owned`, `advance`의 기존 보장을 유지하면서 `record_accepted`, `unfinished_worker`, `record_terminal_failure`를 추가한다. accepted는 같은 attempt·job ID 재생에 멱등이고, 다른 job ID나 attempt 역행은 `InvalidLedgerTransition`으로 막는다.

- [ ] **Step 5: canonical SSE와 안전한 upstream 오류 처리를 이식한다.**

`sse.py`에는 공여 저장소의 `normalize_public_frame()`과 operation-independent 검증을 먼저 이식한다. `upstream.py`에는 `NormalizedUpstreamError`, `normalize_upstream_error()`, `public_error_response()`를 이식하되, 기존 `ManagedStreamingResponse`의 close callback과 안전한 header allowlist를 유지한다.

- [ ] **Step 6: accepted와 terminal 영속화 경계를 분리한다.**

`persistence.py`에 `persist_accepted()`와 `persist_terminal()`을 추가하고 기존 `apply_stream_frame()`은 reconnect 호환 진입점으로 유지한다. terminal transaction은 turn row를 먼저 잠그고, 기존 메시지 history의 정확히 한 번 저장 규칙을 보존한다.

- [ ] **Step 7: 메시지 POST와 recovery를 새 상태 기계에 연결한다.**

`conversation_stream.py`는 accepted를 downstream response start 전에 commit하고, disconnect 뒤에만 recovery를 예약한다. 기존 메시지 `output_ready`의 다음 코드는 그대로 남긴다.

```python
if frame.event == "output_ready" and relay_state.run_id:
    chat_svc.schedule_finalize(
        relay_state.member_id,
        relay_state.character_id,
        relay_state.run_id,
        turn_no=(frame.data or {}).get("turnNo"),
    )
```

- [ ] **Step 8: 메시지 bytes와 정산 예약 회귀 테스트를 추가한다.**

공여 canonical frame 테스트와 함께 기준 저장소의 raw bytes 기대값을 유지하고, 일반 메시지의 terminal `output_ready`가 `schedule_finalize`를 정확히 한 번 호출하는 테스트를 추가한다.

- [ ] **Step 9: 스트림 단위와 통합 테스트를 통과시킨다.**

Run: `uv run pytest -q tests/test_chat_stream_ledger.py tests/test_chat_stream_persistence.py tests/test_chat_stream_recovery.py tests/test_chat_stream_sse.py tests/test_chat_stream_upstream.py tests/test_conversation_stream_api.py tests/test_conversation_stream_integration.py`.

Expected: attempt-aware 메시지 스트림 테스트와 기존 메시지 경로가 모두 통과한다.

- [ ] **Step 10: attempt 기반 상태 기계를 커밋한다.**

```bash
git add app/services/chat_stream app/api/routes/conversation_stream.py \
  tests/test_chat_stream_ledger.py tests/test_chat_stream_persistence.py \
  tests/test_chat_stream_recovery.py tests/test_chat_stream_sse.py \
  tests/test_chat_stream_upstream.py tests/test_conversation_stream_api.py \
  tests/test_conversation_stream_integration.py
git commit -m "feat: harden chat stream attempt recovery"
```

---

### Task 4: Add Revision 037 and Operation-Aware Ledger Identity

**Repository:** `/Users/johnhuh619/projects/backend-deprecated`.

**Donor references:**

- `/Users/johnhuh619/projects/api-server/backend2/alembic/versions/033_chat_stream_operation.py`.
- `/Users/johnhuh619/projects/api-server/backend2/tests/test_chat_stream_operation_migration.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/types.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/ledger.py`.

**Files:**

- Create: `alembic/versions/037_chat_stream_operation.py`.
- Create: `tests/migrations/test_chat_stream_operation_migration.py`.
- Modify: `app/models/chatting/chat_stream_turn.py`.
- Modify: `app/services/chat_stream/types.py`.
- Modify: `app/services/chat_stream/ledger.py`.
- Modify: `tests/test_chat_stream_ledger.py`.

**Interfaces:**

- `StreamOperationKind`은 `MESSAGE`와 `OPENING` 두 값만 가진다.
- 기존 행과 새 일반 메시지는 `message`가 기본값이며, 오프닝은 빈 `user_message`와 `opening` operation을 사용한다.
- 같은 회원의 같은 `client_message_id`를 다른 operation에 재사용하면 `ClientMessageIdReused`가 발생한다.

- [ ] **Step 1: revision·ORM·원장 실패 테스트를 작성한다.**

```python
class StreamOperationKind(StrEnum):
    MESSAGE = "message"
    OPENING = "opening"


class OpeningSource(StrEnum):
    GENERATED = "generated"
    FALLBACK = "fallback"
    PINNED = "pinned"
```

Migration 테스트는 기존 036 행이 037에서 `message`로 backfill되는지, `opening`을 직접 넣을 수 있는지, `other`가 check violation인지 검증한다. 원장 테스트는 `admit()`의 `operation_kind` 인수가 operation을 저장하고 다른 operation 재사용을 거부하는지 검증한다.

- [ ] **Step 2: 집중 테스트가 operation 컬럼 부재로 실패함을 확인한다.**

Run: `MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres uv run pytest -q tests/migrations/test_chat_stream_operation_migration.py tests/test_chat_stream_ledger.py`.

Expected: `037_chat_stream_operation.py`와 `operation_kind`가 없어서 실패한다.

- [ ] **Step 3: revision 037을 작성한다.**

```python
revision = "037_chat_stream_operation"
down_revision = "036_chat_stream_attempt"

op.add_column(
    "chat_stream_turn",
    sa.Column(
        "operation_kind",
        sa.String(length=16),
        nullable=False,
        server_default="message",
    ),
)
```

`ck_chat_stream_turn_operation_kind`를 `message|opening`으로 만들고, `(chat_svc_run_id, operation_kind, status)` 순서의 `ix_chat_stream_turn_run_operation_status`를 만든다. downgrade 순서는 인덱스, 제약조건, 컬럼이다.

- [ ] **Step 4: ORM과 원장에 operation을 합성한다.**

`ChatStreamTurn.operation_kind`는 Python default와 server default가 모두 `StreamOperationKind.MESSAGE`가 되게 한다. `lookup()`과 `admit()`은 operation을 비교하며, 일반 메시지 기존 호출부는 명시적으로 `StreamOperationKind.MESSAGE`를 전달한다.

- [ ] **Step 5: 같은 client ID의 병렬 오프닝 admission도 한 행으로 수렴하는지 검증한다.**

공여 `test_concurrent_opening_client_message_id_admissions_replay_one_turn`을 현재 SQLite fixture에 맞춰 이식하고, 최종 행의 `operation_kind`와 빈 `user_message`를 확인한다.

- [ ] **Step 6: migration과 원장 테스트를 통과시킨다.**

Run: `MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres uv run pytest -q tests/migrations/test_chat_stream_operation_migration.py tests/test_chat_stream_ledger.py tests/test_conversation_stream_api.py`.

Expected: operation migration, 원장, 기존 메시지 API가 모두 통과한다.

- [ ] **Step 7: operation 원장 변경을 커밋한다.**

```bash
git add alembic/versions/037_chat_stream_operation.py \
  app/models/chatting/chat_stream_turn.py app/services/chat_stream/types.py \
  app/services/chat_stream/ledger.py tests/migrations/test_chat_stream_operation_migration.py \
  tests/test_chat_stream_ledger.py
git commit -m "feat: distinguish message and opening streams"
```

---

### Task 5: Port Opening Stream Protocol and Persistence Without Exposing the Route

**Repository:** `/Users/johnhuh619/projects/backend-deprecated`.

**Donor references:**

- `/Users/johnhuh619/projects/api-server/backend2/app/api/schemas/chat_stream.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/sse.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/upstream.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/persistence.py`.
- `/Users/johnhuh619/projects/api-server/backend2/tests/test_opening_stream.py`.

**Files:**

- Modify: `app/api/schemas/chat_stream.py`.
- Modify: `app/services/chat_stream/types.py`.
- Modify: `app/services/chat_stream/sse.py`.
- Modify: `app/services/chat_stream/upstream.py`.
- Modify: `app/services/chat_stream/persistence.py`.
- Modify: `tests/test_chat_stream_sse.py`.
- Modify: `tests/test_chat_stream_upstream.py`.
- Modify: `tests/test_chat_stream_persistence.py`.
- Create: `tests/test_opening_stream.py`.

**Interfaces:**

- `OpeningStreamRequest`는 선택적 `ttsClientId`만 받고 추가 필드는 거부한다.
- `ChatSvcUpstream.open_opening()`은 `/v1/runs/{quoted_run_id}/opening:stream`으로 `clientMessageId`와 선택적 `ttsClientId`만 전송한다.
- 메시지는 `turnNo > 0`, 오프닝은 `turnNo == 0`을 요구한다.
- 오프닝 `output_ready.source`는 `generated|fallback|pinned` 중 하나여야 한다.
- 오프닝 terminal은 캐릭터 대사만 history에 기록하고 사용자 대사는 기록하지 않는다.

- [ ] **Step 1: 공여 오프닝 테스트 중 순수 프로토콜·영속화 사례를 이식한다.**

이 단계에서는 공개 라우트 호출 테스트를 skip하거나 작성하지 않고 다음 서비스 계약만 실패 테스트로 만든다.

- 오프닝 request가 `userMessage`, `clientMessageId`, `stage`를 거부하는지 검증한다.
- upstream body에 `userMessage`가 절대 들어가지 않는지 검증한다.
- 오프닝의 양수 turn 번호와 알 수 없는 source가 protocol error인지 검증한다.
- 신뢰된 `409 OPENING_WINDOW_CLOSED`와 `retryable=false`만 보존되는지 검증한다.
- 오프닝 성공이 캐릭터 history만 한 번 기록하는지 검증한다.
- 같은 run의 일반 메시지가 이미 완료된 뒤 도착한 오프닝이 ledger만 완료하고 history를 추가하지 않는지 검증한다.

- [ ] **Step 2: 새 테스트가 오프닝 타입과 함수 부재로 실패함을 확인한다.**

Run: `uv run pytest -q tests/test_opening_stream.py tests/test_chat_stream_sse.py tests/test_chat_stream_upstream.py tests/test_chat_stream_persistence.py`.

Expected: `OpeningStreamRequest`, `open_opening`, operation validator가 없어서 실패한다.

- [ ] **Step 3: 오프닝 request와 upstream 호출을 구현한다.**

```python
class OpeningStreamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    tts_client_id: str | None = Field(
        default=None,
        alias="ttsClientId",
        min_length=1,
        max_length=255,
    )
```

`open_opening()`은 URL path의 run ID를 quote하고, 내부에서 만든 `X-User-Id`와 `X-RQC-Internal-Token`만 사용한다.

- [ ] **Step 4: operation별 canonical SSE 검증을 구현한다.**

`RelayContractState.operation_kind`에 따라 turn 번호를 검증하고, 오프닝 terminal의 source를 보존한 canonical frame을 만든다. public frame에서 private `runId`와 내부 필드는 계속 제거한다.

- [ ] **Step 5: 오프닝 history 영속화와 lock order를 구현한다.**

`persist_terminal()`은 항상 turn row를 먼저 잠그고 그 다음 room row를 잠근다. `_validate_terminal_operation()`, `_skip_opening_history()`, `_insert_output_ready_history()`를 공여 코드에서 이식한다. 오프닝은 사용자 history를 만들지 않고, 늦은 오프닝은 같은 run의 완료 메시지가 있으면 캐릭터 history도 만들지 않는다.

- [ ] **Step 6: 순수 오프닝 계약 테스트를 통과시킨다.**

Run: `uv run pytest -q tests/test_opening_stream.py tests/test_chat_stream_sse.py tests/test_chat_stream_upstream.py tests/test_chat_stream_persistence.py`.

Expected: 라우트 노출을 제외한 오프닝 protocol과 persistence 테스트가 통과한다.

- [ ] **Step 7: 오프닝 서비스 계층을 커밋한다.**

```bash
git add app/api/schemas/chat_stream.py app/services/chat_stream \
  tests/test_opening_stream.py tests/test_chat_stream_sse.py \
  tests/test_chat_stream_upstream.py tests/test_chat_stream_persistence.py
git commit -m "feat: add opening stream protocol and persistence"
```

---

### Task 6: Expose Opening Streaming and Compose It With Backend Finalization

**Repository:** `/Users/johnhuh619/projects/backend-deprecated`.

**Donor references:**

- `/Users/johnhuh619/projects/api-server/backend2/app/api/routes/conversation_stream.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/recovery.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/config.py`.
- `/Users/johnhuh619/projects/api-server/backend2/tests/test_opening_stream.py`.
- `/Users/johnhuh619/projects/api-server/backend2/tests/test_conversation_stream_integration.py`.

**Files:**

- Modify: `app/config.py`.
- Modify: `.env.example`.
- Modify: `app/api/routes/conversation_stream.py`.
- Modify: `app/services/chat_stream/recovery.py`.
- Modify: `tests/test_chat_stream_config.py`.
- Modify: `tests/test_chat_stream_recovery.py`.
- Modify: `tests/test_opening_stream.py`.
- Modify: `tests/test_conversation_stream_integration.py`.
- Modify: `tests/routes/test_conversations_api.py`.
- Modify: `tests/services/test_chat_svc.py`.

**Interfaces:**

- `CHAT_OPENING_STREAM_ENABLED`은 오프닝 POST만 제어하고 기본값은 false다.
- 결정론적 오프닝 ID는 run ID의 SHA-256 lowercase hex로 만든 `opening:` prefix 문자열이다.
- 오프닝도 capacity lease, accepted-before-response, disconnect recovery, `X-Chat-Turn-Id` 계약을 일반 메시지와 공유한다.
- recovery는 저장된 `operation_kind`를 사용하고 generic GET events endpoint로 오프닝을 복구한다.

- [ ] **Step 1: 공개 오프닝·복구·설정 실패 테스트를 활성화한다.**

공여 `test_opening_stream.py`의 라우트 테스트를 현재 app fixture와 인증 override에 맞춰 이식한다. `test_chat_stream_config.py`에는 기본 false와 env true를 추가한다. recovery 테스트에는 turn 0 source 정상화, 양수 turn 거부, character-only history exactly-once를 추가한다.

- [ ] **Step 2: 테스트가 route와 flag 부재로 실패함을 확인한다.**

Run: `uv run pytest -q tests/test_chat_stream_config.py tests/test_opening_stream.py tests/test_chat_stream_recovery.py tests/test_conversation_stream_integration.py`.

Expected: opening route가 404이고 설정 필드가 없어 실패한다.

- [ ] **Step 3: 결정론적 client ID와 admission을 구현한다.**

```python
def _opening_client_message_id(run_id: str) -> str:
    if not run_id or not run_id.strip():
        raise ValueError("run id must not be blank")
    digest = hashlib.sha256(run_id.encode("utf-8")).hexdigest()
    return f"opening:{digest}"
```

run ID의 앞뒤 공백은 opaque identity의 일부이므로 hash 전에 strip하지 않는다. `_admit_opening()`은 `ensure_run_for_stream()`이 성공한 뒤 같은 run에 대해 안정적인 ID와 `StreamOperationKind.OPENING`으로 ledger를 만든다.

- [ ] **Step 4: 공통 relay와 오프닝 route를 합성한다.**

공여 코드의 `_turn_binding`, `_relay_state_for`, `_prepare_post_stream`, `_relay_post_stream`, `_managed_response`, `_cleanup_pre_response`, `stream_opening`을 이식한다. 일반 메시지와 오프닝은 같은 relay를 사용하되 `open_message`와 `open_opening`만 분기한다.

- [ ] **Step 5: finalize hook을 operation-aware하게 보존한다.**

```python
if (
    frame.event == "output_ready"
    and relay_state.run_id
    and relay_state.operation_kind is StreamOperationKind.MESSAGE
):
    chat_svc.schedule_finalize(
        relay_state.member_id,
        relay_state.character_id,
        relay_state.run_id,
        turn_no=(frame.data or {}).get("turnNo"),
    )
```

테스트는 메시지가 정확히 한 번 예약되고 오프닝은 한 번도 예약되지 않는지 검증한다.

- [ ] **Step 6: 통화 시작 동작이 비동기로 바뀌지 않았는지 고정한다.**

`tests/routes/test_conversations_api.py`에 통화 시작이 `chat_svc.reset_for_new_call(member_id, character_id, slug)`를 호출하지만 `ensure_run()`을 호출하거나 기다리지 않는 테스트를 추가한다. 이 단계에서 `app/api/routes/conversations.py`가 바뀔 이유가 없으며, 테스트가 기존 구현에서 통과해야 한다.

`tests/services/test_chat_svc.py`와 `tests/routes/test_conversations_api.py`에는 통화 종료가 `active_run` 또는 최신 stream run ID를 찾아 `finalize_run()`을 호출하고, 반환된 PASS·FAIL과 axes를 stage·affinity에 반영하는 회귀 테스트를 추가한다. `mission_cleared` 요청값은 chat 정산이 없을 때만 fallback이어야 한다.

- [ ] **Step 7: 오프닝과 기존 메시지·통화 정산 통합 테스트를 실행한다.**

Run: `uv run pytest -q tests/test_opening_stream.py tests/test_chat_stream_recovery.py tests/test_conversation_stream_api.py tests/test_conversation_stream_integration.py tests/routes/test_conversations_api.py tests/services/test_chat_svc.py`.

Expected: 오프닝, 메시지, recovery, background finalize, 통화 시작·종료 정산 회귀가 모두 통과한다.

- [ ] **Step 8: 오프닝 공개 기능을 커밋한다.**

```bash
git add app/config.py .env.example app/api/routes/conversation_stream.py \
  app/services/chat_stream/recovery.py tests/test_chat_stream_config.py \
  tests/test_chat_stream_recovery.py tests/test_opening_stream.py \
  tests/test_conversation_stream_integration.py tests/routes/test_conversations_api.py \
  tests/services/test_chat_svc.py
git commit -m "feat: expose recoverable opening streams"
```

---

### Task 7: Add Revision 038 and the Character Chapter Table

**Repository:** `/Users/johnhuh619/projects/backend-deprecated`.

**Donor references:**

- `/Users/johnhuh619/projects/api-server/backend2/alembic/versions/034_character_chapter.py`.
- `/Users/johnhuh619/projects/api-server/backend2/tests/test_character_chapter_migration.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/models/character/character_chapter.py`.

**Files:**

- Create: `alembic/versions/038_character_chapter.py`.
- Create: `app/models/character/character_chapter.py`.
- Create: `tests/migrations/test_character_chapter_migration.py`.
- Modify: `app/models/character/__init__.py`.
- Modify: `app/models/__init__.py`.
- Create: `tests/test_character_chapter_model.py`.

**Interfaces:**

- revision 038은 빈 `character_chapter` 테이블만 만들고 제품 문구나 캐릭터 행을 삽입하지 않는다.
- 각 캐릭터 안에서 `number`와 `chat_chapter_id`는 각각 unique하며, `number >= 1`, `turn_limit >= 1`을 만족한다.
- 이 단계의 ORM은 revision 038과 일치하도록 content 필드를 non-null로 두고, Task 8에서 UID 슬롯 모델로 완화한다.

- [ ] **Step 1: migration과 모델 실패 테스트를 작성한다.**

Migration 테스트는 037에서 038로 올린 뒤 정확한 컬럼, 두 unique constraint, 두 check constraint, `ix_character_chapter_character_id`, `ON DELETE CASCADE`를 검증한다. 한 캐릭터에 1·2·3번을 넣고 중복 번호와 중복 `chat_chapter_id`가 거부되는지 확인한 뒤 037로 downgrade한다.

- [ ] **Step 2: 새 테이블 부재로 테스트가 실패함을 확인한다.**

Run: `MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres uv run pytest -q tests/migrations/test_character_chapter_migration.py tests/test_character_chapter_model.py`.

Expected: migration과 모델 모듈이 없어서 실패한다.

- [ ] **Step 3: revision 038을 정확한 새 번호로 작성한다.**

```python
revision = "038_character_chapter"
down_revision = "037_chat_stream_operation"
```

컬럼은 `id`, `character_id`, `number`, `chat_chapter_id`, `title`, `goal`, `turn_limit`, `chat_chapter_revision`, `synced_at` 순서로 만든다. 타입과 constraint 이름은 공여 revision 034와 동일하게 유지한다.

- [ ] **Step 4: 중간 ORM 모델과 export를 추가한다.**

`CharacterChapter`를 `app.models.character`와 `app.models` import graph에 등록한다. 아직 `chapter_uid`를 추가하지 않고 content 필드는 revision 038처럼 non-null로 선언한다.

- [ ] **Step 5: migration과 모델 테스트를 통과시킨다.**

Run: `MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres uv run pytest -q tests/migrations/test_character_chapter_migration.py tests/test_character_chapter_model.py`.

Expected: 038 upgrade·downgrade와 ORM metadata 검사가 통과한다.

- [ ] **Step 6: 챕터 테이블을 커밋한다.**

```bash
git add alembic/versions/038_character_chapter.py \
  app/models/character/character_chapter.py app/models/character/__init__.py \
  app/models/__init__.py tests/migrations/test_character_chapter_migration.py \
  tests/test_character_chapter_model.py
git commit -m "feat: add character chapter ledger table"
```

---

### Task 8: Add Revision 039 With Stable Character and Chapter UIDs

**Repository:** `/Users/johnhuh619/projects/backend-deprecated`.

**Donor references:**

- `/Users/johnhuh619/projects/api-server/backend2/alembic/versions/035_character_uid.py`.
- `/Users/johnhuh619/projects/api-server/backend2/tests/test_character_uid_migration.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/models/character/character.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/models/character/character_chapter.py`.

**Files:**

- Create: `alembic/versions/039_character_uid.py`.
- Create: `tests/migrations/test_character_uid_migration.py`.
- Modify: `app/models/character/character.py`.
- Modify: `app/models/character/character_chapter.py`.
- Modify: `tests/test_character_chapter_model.py`.
- Modify: `tests/models/test_erd_v2_columns.py`.

**Interfaces:**

- 모든 캐릭터는 non-null unique `character_uid`를 가진다.
- 모든 챕터 슬롯은 non-null unique `chapter_uid`를 가지며 캐릭터마다 정확히 1·2·3번 슬롯이 존재한다.
- 슬롯의 `chat_chapter_id`, `title`, `goal`, `turn_limit`, `synced_at`은 카탈로그 동기화 전까지 NULL일 수 있다.
- 기존 다섯 정본 캐릭터와 15개 챕터 UID는 공여 저장소와 바이트 단위로 동일해야 한다.

- [ ] **Step 1: 고정 UID와 슬롯 보존 migration 테스트를 작성한다.**

038 상태에 고정 슬러그 캐릭터 하나, 비고정 캐릭터 하나, 기존 챕터 행 하나를 넣은 뒤 039로 올려 다음을 검증한다.

- 기존 캐릭터와 챕터 PK가 유지되는지 검증한다.
- 기존 content가 유지되고 부족한 1·2·3 슬롯이 생성되는지 검증한다.
- 모든 UID가 non-null·unique인지 검증한다.
- content 열이 nullable로 완화되는지 검증한다.
- downgrade가 UID 컬럼과 unique constraint만 제거하고 슬롯과 완화된 content를 보존하는지 검증한다.

- [ ] **Step 2: revision 039 부재로 migration 테스트가 실패함을 확인한다.**

Run: `MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres uv run pytest -q tests/migrations/test_character_uid_migration.py tests/test_character_chapter_model.py`.

Expected: `039_character_uid.py`와 UID 컬럼이 없어서 실패한다.

- [ ] **Step 3: 공여 UID 상수를 정확히 이식한다.**

```python
FIXED_UIDS = {
    "lee-seoyeon": "c6fca6ba-406f-4ec2-a3dd-9677f7215dfe",
    "lee-haeun": "481c1c0e-d1c8-46c1-bd9c-823660c1e39a",
    "han-somin": "b505a441-2f48-4616-9c87-d6a16589d7b5",
    "park-sera": "79a8a81a-aa02-4a97-b4de-36e37bd923ae",
    "seo-jian": "d52fae6c-e439-4b47-beb7-8c00485be58f",
}

FIXED_CHAPTER_UIDS = {
    "lee-seoyeon": (
        "74d2ca6b-83b0-4cc4-94c2-5d61e0962166",
        "4b0be885-922a-406c-9f66-31a048155c93",
        "d0a2c19d-3ea5-4d37-9f7a-0fcea8a37ac5",
    ),
    "lee-haeun": (
        "4a0d2292-c644-42ad-852f-97a892854fdd",
        "6eb9ae63-edb9-474f-98ce-53157c52098c",
        "d6d0bf24-001e-4b74-9990-a1307f684c57",
    ),
    "han-somin": (
        "495aea8d-fd46-474b-a1b3-62d718020e03",
        "e9558ae6-4120-4e5c-a683-9d578d428cf6",
        "75a6e87b-601b-4a5b-90bc-4dd8e71dd9d1",
    ),
    "park-sera": (
        "8912e677-4f33-47b5-9cc3-a4a5c4c2a9e9",
        "e91b589c-5f3a-47eb-a5f7-1cb27fc5ffe1",
        "63d777c8-a83c-430f-b58b-8dd2911e3c4a",
    ),
    "seo-jian": (
        "d999f04d-58ec-47d5-863f-551d92f977b2",
        "a680cd90-ccf9-4e4e-9001-be0b2a9c95b3",
        "290a798c-aa11-4d8b-815f-a69594e25f01",
    ),
}
```

- [ ] **Step 4: revision 039를 공여 migration과 같은 순서로 작성한다.**

```python
revision = "039_character_uid"
down_revision = "038_character_chapter"
```

먼저 UID 컬럼을 nullable로 추가하고 content 열을 완화한다. 고정 다섯 캐릭터는 위 상수로, 나머지 기존 행은 `uuid.uuid4()`로 backfill한다. 각 캐릭터의 기존 슬롯을 재사용하면서 빠진 번호만 만들고, 마지막에 UID를 non-null로 바꾸고 `uq_character_uid`, `uq_character_chapter_uid`를 생성한다.

- [ ] **Step 5: 최종 ORM을 기존 백엔드 모델과 합성한다.**

`Character`에는 다음 필드만 추가하고 기존 `call_enabled`, `is_active`, `chat_character_id`, `character_stage` 및 모든 relationship은 그대로 보존한다.

```python
character_uid: Mapped[uuid.UUID] = mapped_column(
    Uuid(as_uuid=True), nullable=False, unique=True, default=uuid.uuid4
)
```

`CharacterChapter`에는 `chapter_uid`를 추가하고 content 필드를 `Optional`로 바꾸며 `turn_limit IS NULL OR turn_limit >= 1` 제약을 사용한다.

- [ ] **Step 6: 단일 Alembic head와 UID migration을 검증한다.**

Run: `uv run alembic heads`.

Expected: `039_character_uid (head)` 한 줄만 출력된다.

Run: `MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres uv run pytest -q tests/migrations/test_character_uid_migration.py tests/test_character_chapter_model.py tests/models/test_erd_v2_columns.py`.

Expected: UID, 슬롯, 레거시 캐릭터 컬럼 보존 테스트가 모두 통과한다.

- [ ] **Step 7: 최종 스키마 head를 커밋한다.**

```bash
git add alembic/versions/039_character_uid.py \
  app/models/character/character.py app/models/character/character_chapter.py \
  tests/migrations/test_character_uid_migration.py \
  tests/test_character_chapter_model.py tests/models/test_erd_v2_columns.py
git commit -m "feat: assign stable character and chapter identities"
```

---

### Task 9: Port Chapter Catalog Sync and Admin/Public Chapter APIs

**Repository:** `/Users/johnhuh619/projects/backend-deprecated`.

**Donor references:**

- `/Users/johnhuh619/projects/api-server/backend2/app/services/character/chapter_sync.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/character/ledger.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/api/schemas/chapter.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/api/schemas/admin.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/api/routes/admin.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/api/routes/characters.py`.
- `/Users/johnhuh619/projects/api-server/backend2/tests/test_character_chapter_sync.py`.
- `/Users/johnhuh619/projects/api-server/backend2/tests/test_character_chapter_api.py`.
- `/Users/johnhuh619/projects/api-server/backend2/tests/test_admin_character_api.py`.

**Files:**

- Create: `app/services/character/chapter_sync.py`.
- Create: `app/api/schemas/chapter.py`.
- Create: `tests/test_character_chapter_sync.py`.
- Create: `tests/test_character_chapter_api.py`.
- Create: `tests/test_admin_character_api.py`.
- Modify: `app/services/character/ledger.py`.
- Modify: `app/services/character/__init__.py`.
- Modify: `app/api/schemas/admin.py`.
- Modify: `app/api/routes/admin.py`.
- Modify: `app/api/routes/characters.py`.

**Interfaces:**

- `fetch_catalog(slug)`은 `(True, payload)`, `(False, None)`, `(None, None)` 중 하나를 반환하고 `verify_chat_slug()`은 이 함수에 위임한다.
- `parse_chapters(payload)`는 정확히 세 장의 chapter와 character/chapter UID, stage, content를 검증한다.
- `apply_chapters()`는 UID를 대조한 뒤 기존 세 슬롯의 content 열만 갱신하고 commit하지 않는다.
- 활성화와 수동 재동기화는 같은 `_sync_chapters_or_raise()` 경로를 사용한다.
- 공개 chapter GET은 content가 채워진 슬롯만 number 순서로 반환한다.

- [ ] **Step 1: parser와 transaction 실패 테스트를 이식한다.**

`tests/test_character_chapter_sync.py`는 다음을 검증한다.

- `entryStage`가 1=`STRANGER`, 2=`ACQUAINTANCE`, 3=`FLIRTING`인지 검증한다.
- chapter 수가 정확히 3이고 number가 중복되지 않는지 검증한다.
- character UID와 각 chapter UID가 원장 슬롯과 일치하는지 검증한다.
- malformed UUID, 빈 content, 잘못된 `turnLimit`, UID mismatch가 `ChapterSyncError`인지 검증한다.
- 실패 시 기존 슬롯 content와 UID가 하나도 바뀌지 않는지 검증한다.

- [ ] **Step 2: 관리자·공개 API 실패 테스트를 이식하고 레거시 응답 필드를 함께 고정한다.**

관리자 테스트는 생성 시 UID와 3개 슬롯이 생기는지, 활성화 404·422·503, 재동기화 rollback, `characterUid`, `chapterSlots`, `isActive`를 검증한다. 동시에 기존 응답의 `voiceId`, `name`, `handle`, 프로필 필드가 남는지 확인한다. 공개 테스트는 GET chapter의 404와 content-filled filtering을 검증한다.

- [ ] **Step 3: 새 테스트가 서비스와 route 부재로 실패함을 확인한다.**

Run: `uv run pytest -q tests/test_character_chapter_sync.py tests/test_character_chapter_api.py tests/test_admin_character_api.py`.

Expected: chapter sync 모듈과 두 경로가 없어서 실패한다.

- [ ] **Step 4: parser와 apply service를 이식한다.**

```python
class ChapterSyncError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ParsedCatalog:
    character_uid: str
    chapters: list[ParsedChapter]


@dataclass(frozen=True)
class SyncResult:
    synced: int
    synced_at: datetime
    chapters: list[CharacterChapter]
```

`apply_chapters(db, character_id, character_uid, parsed)`는 `list_chapters()`로 세 슬롯을 읽고 UID를 모두 검증한 뒤 같은 timestamp로 content를 갱신한다.

- [ ] **Step 5: 캐릭터 원장 create와 catalog fetch를 합성한다.**

`create_character()`는 캐릭터를 flush한 다음 1·2·3번 `CharacterChapter`를 생성한다. 기존 placeholder voice 생성 동작은 유지한다. `_MUTABLE_FIELDS`에는 기존 필드를 유지하면서 `is_active`만 추가한다. `fetch_catalog()`은 status 200만 JSON dict를 반환하고, 404는 미발행, 나머지 status·파싱 실패·네트워크 실패는 검증 불가로 처리한다.

- [ ] **Step 6: admin schema를 기존 필드와 합성한다.**

`AdminCharacterCreate`와 `AdminCharacterUpdate`의 기존 필드를 유지하면서 slug pattern, `isActive`, UID·slot 응답을 추가한다. `call_enabled` ORM이나 레거시 API 필드를 공여 schema로 덮어쓰지 않는다.

```python
class AdminChapterSlotResponse(BaseModel):
    number: int
    chapter_uid: uuid.UUID = Field(serialization_alias="chapterUid")
    model_config = ConfigDict(from_attributes=True)
```

- [ ] **Step 7: 활성화와 수동 sync를 fail-closed로 구현한다.**

`get_character_for_update()`는 행 잠금 SELECT의 `FOR UPDATE`를 사용한다. 활성화하려는 요청은 slug와 catalog를 검증하고 chapter sync가 성공한 같은 transaction에서만 `is_active=true`를 commit한다. 미발행은 422, 검증 불가는 503, UID·stage·content 불일치는 422, 없는 캐릭터는 404를 반환한다.

- [ ] **Step 8: 공개와 관리자 route를 추가한다.**

다음 두 경로를 추가한다.

```text
GET  /api/v1/characters/{character_id}/chapters
POST /api/v1/admin/characters/{character_id}/chapters/sync
```

공개 응답에는 member별 journey를 합치지 않고 로컬 catalog 사본만 반환한다.

- [ ] **Step 9: 챕터 집중 테스트와 기존 관리자 회귀를 통과시킨다.**

Run: `uv run pytest -q tests/test_character_chapter_sync.py tests/test_character_chapter_api.py tests/test_admin_character_api.py tests/routes/test_admin.py tests/routes/test_character_profile.py tests/routes/test_call_videos.py`.

Expected: 신규 chapter API와 기존 관리자·프로필·통화 응답이 모두 통과한다.

- [ ] **Step 10: chapter sync와 API를 커밋한다.**

```bash
git add app/services/character/chapter_sync.py app/services/character/ledger.py \
  app/services/character/__init__.py app/api/schemas/chapter.py \
  app/api/schemas/admin.py app/api/routes/admin.py app/api/routes/characters.py \
  tests/test_character_chapter_sync.py tests/test_character_chapter_api.py \
  tests/test_admin_character_api.py
git commit -m "feat: synchronize character chapter catalogs"
```

---

### Task 10: Preserve Visibility, Stage, Call, and Final Route Union Contracts

**Repository:** `/Users/johnhuh619/projects/backend-deprecated`.

**Donor references:**

- `/Users/johnhuh619/projects/api-server/backend2/tests/test_character_visibility.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/character/character_list.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/character/character_get.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/character/explore.py`.
- `/Users/johnhuh619/projects/api-server/backend2/app/services/chat_stream/context.py`.

**Files:**

- Create: `tests/test_character_visibility.py`.
- Modify only if tests fail: `app/services/character/character_list.py`.
- Modify only if tests fail: `app/services/character/character_get.py`.
- Modify only if tests fail: `app/services/character/explore.py`.
- Modify only if tests fail: `app/services/character/follow.py`.
- Modify only if tests fail: `app/services/character/video.py`.
- Modify only if tests fail: `app/services/chat_stream/context.py`.
- Modify: `tests/test_api_surface_contract.py`.
- Modify: `tests/routes/test_character_profile.py`.
- Modify: `tests/routes/test_call_videos.py`.
- Modify: `tests/routes/test_members_me.py`.

**Interfaces:**

- 비활성 캐릭터는 공개 목록·검색·탐색·상세·신규 follow·swipe·stream·call에서 없는 것처럼 보인다.
- 기존 follow·history 행은 삭제하지 않으며, 비활성 캐릭터의 unfollow와 과거 history 조회는 계속 허용한다.
- 관리자 원장은 비활성 캐릭터와 UID·slot을 계속 볼 수 있다.
- 최종 OpenAPI 표면은 legacy 표면과 신규 세 경로의 정확한 합집합이다.

- [ ] **Step 1: 공여 visibility 테스트 전체를 현재 모델과 fixture에 맞춰 이식한다.**

공여 테스트가 다루는 list, search, explore, profile, following, follow, unfollow, video exists, swipe, stream context, call, message, shorts, gallery, paid photo, admin visibility 사례를 유지한다. 기준 저장소의 `character_stage`와 `call_enabled` 필드는 fixture에서 기본값을 사용한다.

- [ ] **Step 2: visibility 테스트를 실행하고 실제로 빠진 필터만 확인한다.**

Run: `uv run pytest -q tests/test_character_visibility.py`.

Expected: 이미 이식된 필터는 통과하고 기준 저장소에 빠진 공개 경로만 실패한다.

- [ ] **Step 3: 실패한 공개 query에만 `Character.is_active.is_(True)`를 추가한다.**

관리자 query, 기존 history 조회, unfollow에는 필터를 추가하지 않는다. public service가 캐릭터 존재를 확인할 때는 inactive를 404처럼 취급한다.

- [ ] **Step 4: 레거시 캐릭터 profile과 stage·call 필드를 회귀 테스트로 고정한다.**

테스트는 `stage_preview_urls`, `stage_success_urls`, `stage_fail_urls`, `stage_photo_urls`, `available_stages`, `stage`, `call_enabled`, `stages`, `affinity`가 유지되는지 검증한다. chapter 응답은 별도 endpoint에만 추가하고 이 필드를 삭제하거나 의미를 바꾸지 않는다.

- [ ] **Step 5: 최종 route 집합을 정확히 검증한다.**

`tests/test_api_surface_contract.py`에 다음 상수를 추가한다.

```python
CONSOLIDATION_ADDITIONS = {
    "/api/v1/admin/characters/{character_id}/chapters/sync": {"POST"},
    "/api/v1/characters/{character_id}/chapters": {"GET"},
    "/api/v1/conversations/{character_ref}/opening:stream": {"POST"},
}


def test_final_api_surface_is_the_exact_approved_union():
    assert _surface() == LEGACY_METHODS_BY_PATH | CONSOLIDATION_ADDITIONS
```

- [ ] **Step 6: 보존 대상 route와 visibility 전체를 검증한다.**

Run: `uv run pytest -q tests/test_api_surface_contract.py tests/test_character_visibility.py tests/routes/test_character_profile.py tests/routes/test_call_videos.py tests/routes/test_members_me.py tests/services/test_push_token.py tests/services/test_push_send.py tests/test_logging_config.py`.

Expected: 최종 합집합과 레거시 기능 보존 테스트가 모두 통과한다.

- [ ] **Step 7: visibility와 합집합 계약을 커밋한다.**

```bash
git add tests/test_character_visibility.py tests/test_api_surface_contract.py \
  tests/routes/test_character_profile.py tests/routes/test_call_videos.py \
  tests/routes/test_members_me.py app/services/character app/services/chat_stream/context.py
git commit -m "fix: preserve legacy behavior in unified character api"
```

커밋 전에 `git diff --cached --name-only`을 확인하고, 테스트가 이미 통과하여 수정하지 않은 service 파일은 staging 목록에 포함하지 않는다.

---

### Task 11: Build a Unified Seed Bundle and Verify Fresh-Database Idempotency

**Repository:** `/Users/johnhuh619/projects/backend-deprecated`.

**Files:**

- Modify: `scripts/seed.py`.
- Modify: `data/seed/content.json`.
- Create: `tests/test_seed_bundle_contract.py`.
- Create: `tests/migrations/test_seed_roundtrip.py`.

**Interfaces:**

- seed bundle revision은 정확히 `039_character_uid`다.
- 기존 미디어·stage·gallery·shorts·clip 콘텐츠를 그대로 유지하면서 character UID와 3개 chapter 슬롯을 추가한다.
- seed load는 SQLAlchemy `Uuid` 컬럼을 `uuid.UUID`로 decode한다.
- 빈 PostgreSQL head에서 첫 load는 삽입하고 두 번째 load는 PK 기준으로 건너뛰어 같은 행 수를 유지한다.

- [ ] **Step 1: seed bundle 정적 계약 실패 테스트를 작성한다.**

테스트는 다음 정규화를 정확히 검증한다.

```python
EXPECTED_HANDLES = {
    2: "lee-seoyeon",
    3: "yui",
    4: "park-sera",
    5: "lee-haeun",
    6: "han-somin",
    7: "daeun",
    8: "seo-jian",
}

EXPECTED_DELEGATED = {
    2: "lee-seoyeon",
    4: "park-sera",
    5: "lee-haeun",
    6: "han-somin",
    8: "seo-jian",
}

EXPECTED_NONDELEGATED_UIDS = {
    "yui": "ca032208-a974-58be-943f-c649315bea1d",
    "daeun": "4f2bfbbb-5ddb-5377-8e7d-898f56c731ec",
}
```

기존 `seoyeon`, `sera`, `haeun`, `somin`, `jian` handle은 각각 `lee-seoyeon`, `park-sera`, `lee-haeun`, `han-somin`, `seo-jian`으로 바뀌어야 한다. 이 다섯 정본 캐릭터의 `chat_character_id`는 canonical handle과 같게 적재하고, 추가 보존 캐릭터인 `yui`와 `daeun`만 NULL 위임 상태를 유지한다. 기존 일곱 캐릭터는 테스트 배포의 기존 노출 의미를 유지하도록 `is_active=true`로 적재한다.

- [ ] **Step 2: chapter slot 정적 계약을 실패 테스트로 추가한다.**

각 character ID 2부터 8까지 정확히 세 슬롯을 만들고 slot row ID는 `(character_id - 2) * 3 + number`로 계산하여 1부터 21까지 사용한다. content와 sync 열은 NULL로 시작한다. `yui`와 `daeun` chapter UID는 다음 고정 UUIDv5 결과를 사용한다.

```python
EXPECTED_NONDELEGATED_CHAPTER_UIDS = {
    "yui": (
        "682ec65a-47db-58ca-af00-37d625bda195",
        "3133331d-b81a-5c83-848b-5efee750b794",
        "116c6f1e-d6ac-577a-bf77-de17474b5571",
    ),
    "daeun": (
        "9ee7afad-e25b-51b0-9336-5c02d6bbdd8a",
        "ec6ed41b-3a8c-5f55-bdf7-c1c2f4e4169d",
        "7acb72dd-2143-5fdd-ac88-354ab2790b8e",
    ),
}
```

나머지 다섯 캐릭터는 Task 8의 `FIXED_CHAPTER_UIDS`를 그대로 사용한다.

- [ ] **Step 3: 정적 seed 테스트가 현재 033 bundle에서 실패함을 확인한다.**

Run: `uv run pytest -q tests/test_seed_bundle_contract.py`.

Expected: revision, UID 컬럼, handle, chapter table이 모두 기대와 달라 실패한다.

- [ ] **Step 4: seed loader가 UUID를 decode하도록 수정한다.**

`SEED_TABLES`에 `character_chapter`를 character 다음 위치에 추가한다. `_decode()`는 대상 컬럼이 `sqlalchemy.Uuid`이고 raw가 문자열이면 `uuid.UUID(raw)`를 반환한다. 기존 datetime, JSON, enum decode와 공통 컬럼 skip 동작은 유지한다.

- [ ] **Step 5: 기존 content bundle을 039 형식으로 기계적으로 갱신한다.**

기존 table과 row를 삭제하거나 재수출하지 않고 다음만 적용한다.

- `alembic_revision`을 `039_character_uid`로 바꾼다.
- character columns에 `character_uid`, `is_active`를 추가하고 일곱 행을 위 계약에 맞춘다.
- `table_order`와 `tables`에 `character_chapter`를 추가하고 21개 빈 슬롯을 넣는다.
- 기존 media, tag, voice, stage, story, clip, photo, gallery, shorts row와 PK는 바꾸지 않는다.

- [ ] **Step 6: 빈 PostgreSQL 왕복 테스트를 작성한다.**

`tests/migrations/test_seed_roundtrip.py`는 임시 DB에 `alembic upgrade head`를 수행하고 `scripts.seed.cmd_load()`를 두 번 호출한다. 첫 load 뒤 character가 7개, chapter가 21개인지 확인하고, 두 번째 load 뒤 동일한 PK·UID 집합과 행 수가 유지되는지 검증한다.

- [ ] **Step 7: 정적·실DB seed 테스트를 통과시킨다.**

Run: `MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres uv run pytest -q tests/test_seed_bundle_contract.py tests/migrations/test_seed_roundtrip.py`.

Expected: 빈 039 DB에 seed가 적재되고 두 번째 load가 중복 없이 통과한다.

- [ ] **Step 8: seed info가 비밀값이나 본문을 출력하지 않는지 확인한다.**

Run: `uv run python -m scripts.seed --file data/seed/content.json info`.

Expected: 연결된 테스트 DB 기준으로 table별 행 수만 출력하고 콘텐츠 본문은 출력하지 않는다.

- [ ] **Step 9: 통합 seed를 커밋한다.**

```bash
git add scripts/seed.py data/seed/content.json \
  tests/test_seed_bundle_contract.py tests/migrations/test_seed_roundtrip.py
git commit -m "feat: seed unified character and chapter ledger"
```

---

### Task 12: Document, Run in CI, Build, and Fully Verify the Unified Backend

**Repository:** `/Users/johnhuh619/projects/backend-deprecated`.

**Files:**

- Modify: `README.md`.
- Modify: `.env.example`.
- Modify: `.github/workflows/ci.yml`.
- Create: `tests/test_runtime_artifact_contract.py`.

**Interfaces:**

- README는 최종 repository ownership, migration head, seed, feature flags, 서비스 의존 관계를 설명한다.
- CI는 SQLite unit tests뿐 아니라 실제 PostgreSQL migration·seed roundtrip 테스트도 실행한 뒤에만 이미지를 발행한다.
- Docker image는 Alembic, app, scripts, 통합 seed를 포함하며 production CMD에는 reload가 없다.

- [ ] **Step 1: runtime artifact 계약 테스트를 작성한다.**

```python
from pathlib import Path


ROOT = Path(__file__).parents[1]


def test_production_image_contains_migrations_scripts_and_seed():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "COPY alembic ./alembic" in dockerfile
    assert "COPY scripts ./scripts" in dockerfile
    assert "COPY data/seed ./data/seed" in dockerfile
    assert "ENTRYPOINT" not in dockerfile
    assert "--reload" not in dockerfile


def test_ci_publishes_only_after_tests():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "needs: [test]" in workflow
    assert "needs.test.result == 'success'" in workflow
```

- [ ] **Step 2: 현재 Docker·CI 보존 계약이 통과하는지 확인한다.**

Run: `uv run pytest -q tests/test_runtime_artifact_contract.py`.

Expected: 현재 안전한 Docker·publish gate를 그대로 유지하므로 통과한다.

- [ ] **Step 3: CI test job에 PostgreSQL 16 service를 추가한다.**

```yaml
services:
  postgres:
    image: postgres:16
    env:
      POSTGRES_PASSWORD: postgres
    ports:
      - 5432:5432
    options: >-
      --health-cmd "pg_isready -U postgres"
      --health-interval 5s
      --health-timeout 5s
      --health-retries 10
env:
  MIGRATION_TEST_DATABASE_URL: postgresql://postgres:postgres@127.0.0.1:5432/postgres
```

기존 `uv sync --frozen`과 `uv run pytest -q`는 그대로 사용한다. migration fixture가 각 테스트마다 별도 DB를 만들므로 test 간 데이터를 공유하지 않는다.

- [ ] **Step 4: `.env.example`을 최종 설정 surface와 맞춘다.**

다음 값은 예시이며 비밀값이 아니다.

```dotenv
CHAT_STREAM_ENABLED=false
CHAT_OPENING_STREAM_ENABLED=false
CHAT_STREAM_RECOVERY_TIMEOUT_SECONDS=180
CHAT_STREAM_RECOVERY_RETRY_SECONDS=1
CHAT_STREAM_MAX_FRAME_BYTES=262144
CHAT_STREAM_SHUTDOWN_GRACE_SECONDS=5
CHAT_STREAM_MAX_CONCURRENT_STREAMS=100
CHAT_STREAM_MAX_CONCURRENT_RECOVERIES=20
CHAT_STREAM_HTTP_MAX_CONNECTIONS=120
CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS=20
```

기존 `CHAT_SVC_BASE_URL`, `CHAT_SVC_INTERNAL_TOKEN`, LLM, S3, TTS, push 예시를 제거하지 않는다.

- [ ] **Step 5: README에 통합 소유권과 실행 절차를 추가한다.**

다음 내용을 명시한다.

- 이 저장소가 `api-svc`의 유일한 build·deploy source라는 점을 명시한다.
- `api-server`는 더 이상 dev 배포 source가 아니라는 점을 명시한다.
- `uv run alembic upgrade head` 다음 `uv run python -m scripts.seed load` 순서를 명시한다.
- `CHAT_STREAM_ENABLED`과 `CHAT_OPENING_STREAM_ENABLED`이 각각 메시지·오프닝 신규 admission을 제어한다는 점을 명시한다.
- `chat-svc`가 대화·journey·finalize 정본이고 API가 인증·원장·relay·call orchestration을 소유한다는 점을 명시한다.
- 최종 head가 `039_character_uid`라는 점을 명시한다.

- [ ] **Step 6: 전체 unit·integration·migration suite를 실행한다.**

Run: `MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres uv run pytest -q`.

Expected: 전체 suite가 통과하고 migration 관련 skip이 없다.

- [ ] **Step 7: Alembic 구조와 코드 품질을 확인한다.**

Run: `uv run alembic heads`.

Expected: `039_character_uid (head)` 한 줄만 출력된다.

Run: `uv run alembic history`.

Expected: `035_character_handle_slug -> 036_chat_stream_attempt -> 037_chat_stream_operation -> 038_character_chapter -> 039_character_uid`가 선형으로 이어진다.

Run: `git diff --check`.

Expected: whitespace 오류가 없다.

- [ ] **Step 8: production 이미지를 실제로 build하고 내용물을 검사한다.**

```bash
docker build --platform linux/arm64 -t api-svc:consolidated .
docker run --rm --entrypoint sh api-svc:consolidated -c \
  'test -f alembic/versions/039_character_uid.py && test -f scripts/seed.py && test -f data/seed/content.json'
docker inspect api-svc:consolidated --format '{{json .Config.Cmd}}'
```

Expected: 파일 검사가 성공하고 CMD는 `uvicorn app.main:app --host 0.0.0.0 --port 8000`이며 reload가 없다.

- [ ] **Step 9: 문서·CI·artifact 계약을 커밋한다.**

```bash
git add README.md .env.example .github/workflows/ci.yml \
  tests/test_runtime_artifact_contract.py
git commit -m "docs: finalize unified api runtime contract"
```

- [ ] **Step 10: 생존 저장소 변경 범위를 최종 검토한다.**

Run: `git diff --stat 8843d64..HEAD`.

Expected: 변경이 `backend-deprecated` 내부의 계획된 app, migration, tests, seed, docs, CI 파일에만 존재하며 `api-server` 파일은 포함되지 않는다.

---

### Task 13: Move the API Environment File Into the Deployment-Owned Layout

**Repository:** `/Users/johnhuh619/projects/.env`.

**Files:**

- Move: `backend/.env` to `dev/api-svc/.env`.
- Preserve: `AuthKey_66K5JJ88S4.p8`.
- Preserve: `image-pipeline`.

**Interfaces:**

- dev API 설정 원본은 정확히 `dev/api-svc/.env`가 된다.
- Terraform과 ECS task definition이 관리하는 `POSTGRES_PASSWORD`, `CHAT_SVC_BASE_URL`, `CHAT_SVC_INTERNAL_TOKEN`은 env file에 중복 정의하지 않는다.
- env file은 메시지·오프닝 feature flag와 stream 조정값을 명시적으로 소유한다.

- [ ] **Step 1: 별도 브랜치를 만들고 기존 파일의 키 이름만 확인한다.**

```bash
git switch -c codex/api-svc-env-layout
sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' backend/.env | sort
```

Expected: 키 이름만 출력되고 값은 출력되지 않는다.

- [ ] **Step 2: 환경 파일을 배포 계약 경로로 이동한다.**

```bash
mkdir -p dev/api-svc
git mv backend/.env dev/api-svc/.env
```

- [ ] **Step 3: Terraform 관리 키를 secret-safe 방식으로 제거하고 stream 값을 추가한다.**

파일 내용을 stdout이나 Git diff로 출력하지 않는 일회성 변환을 사용한다. 변환은 `POSTGRES_PASSWORD`, `CHAT_SVC_BASE_URL`, `CHAT_SVC_INTERNAL_TOKEN`만 제거하고 다음 key-value를 idempotent하게 추가하거나 갱신한다.

```dotenv
CHAT_STREAM_ENABLED=true
CHAT_OPENING_STREAM_ENABLED=true
CHAT_STREAM_RECOVERY_TIMEOUT_SECONDS=180
CHAT_STREAM_RECOVERY_RETRY_SECONDS=1
CHAT_STREAM_MAX_FRAME_BYTES=262144
CHAT_STREAM_SHUTDOWN_GRACE_SECONDS=5
CHAT_STREAM_MAX_CONCURRENT_STREAMS=100
CHAT_STREAM_MAX_CONCURRENT_RECOVERIES=20
CHAT_STREAM_HTTP_MAX_CONNECTIONS=120
CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS=20
```

다음 bulk mechanical rewrite는 기존의 나머지 줄을 메모리 안에서 그대로 보존하고 값을 출력하지 않는다.

```bash
python - <<'PY'
from pathlib import Path

path = Path("dev/api-svc/.env")
drop = {"POSTGRES_PASSWORD", "CHAT_SVC_BASE_URL", "CHAT_SVC_INTERNAL_TOKEN"}
updates = {
    "CHAT_STREAM_ENABLED": "true",
    "CHAT_OPENING_STREAM_ENABLED": "true",
    "CHAT_STREAM_RECOVERY_TIMEOUT_SECONDS": "180",
    "CHAT_STREAM_RECOVERY_RETRY_SECONDS": "1",
    "CHAT_STREAM_MAX_FRAME_BYTES": "262144",
    "CHAT_STREAM_SHUTDOWN_GRACE_SECONDS": "5",
    "CHAT_STREAM_MAX_CONCURRENT_STREAMS": "100",
    "CHAT_STREAM_MAX_CONCURRENT_RECOVERIES": "20",
    "CHAT_STREAM_HTTP_MAX_CONNECTIONS": "120",
    "CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS": "20",
}
seen: set[str] = set()
output: list[str] = []
for line in path.read_text(encoding="utf-8").splitlines():
    key, separator, value = line.partition("=")
    if not separator or not key or not key.replace("_", "A").isalnum():
        output.append(line)
        continue
    if key in drop:
        continue
    if key in updates:
        if key not in seen:
            output.append(f"{key}={updates[key]}")
            seen.add(key)
        continue
    output.append(line)
for key, value in updates.items():
    if key not in seen:
        output.append(f"{key}={value}")
path.write_text("\n".join(output) + "\n", encoding="utf-8")
PY
```

변환 도중 기존의 다른 key-value 줄, 주석, 빈 줄은 보존한다. 내부 token이나 DB password를 새 값으로 생성하거나 복사하지 않는다.

- [ ] **Step 4: 키 집합과 누락만 검증한다.**

다음 required file-owned key가 모두 한 번씩 존재하고 값이 비어 있지 않은지 확인한다.

```text
DEBUG
POSTGRES_HOST
POSTGRES_PORT
POSTGRES_USER
POSTGRES_DB
JWT_SECRET
ALLOWED_HOSTS
CORS_ORIGINS
CHAT_STREAM_ENABLED
CHAT_OPENING_STREAM_ENABLED
CHAT_STREAM_RECOVERY_TIMEOUT_SECONDS
CHAT_STREAM_RECOVERY_RETRY_SECONDS
CHAT_STREAM_MAX_FRAME_BYTES
CHAT_STREAM_SHUTDOWN_GRACE_SECONDS
CHAT_STREAM_MAX_CONCURRENT_STREAMS
CHAT_STREAM_MAX_CONCURRENT_RECOVERIES
CHAT_STREAM_HTTP_MAX_CONNECTIONS
CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS
```

`POSTGRES_PASSWORD`, `CHAT_SVC_BASE_URL`, `CHAT_SVC_INTERNAL_TOKEN`이 파일에 없는지도 확인한다. 검증 결과는 `missing key` 또는 `managed key duplicated`의 키 이름만 출력한다.

- [ ] **Step 5: 값이 노출되지 않는 변경 요약만 확인한다.**

Run: `git status --short`.

Expected: 이동된 env file만 표시된다.

Run: `git diff --name-status`.

Expected: `backend/.env`에서 `dev/api-svc/.env`로의 이동만 표시된다.

`git diff`와 `git show`는 실행하지 않는다.

- [ ] **Step 6: 환경 저장소 변경을 별도로 커밋한다.**

```bash
git add -A -- backend dev/api-svc
git commit -m "chore: align dev api environment layout"
```

- [ ] **Step 7: Task 14 검증이 완료된 뒤 이 커밋을 환경 저장소 main에 반영한다.**

배포 workflow가 checkout하는 원격 `.env/main`에 이 커밋이 없으면 API 배포 사전검사가 실패해야 한다. 따라서 백엔드 기능 브랜치보다 먼저 merge와 push를 완료한다.

---

### Task 14: Make API Deployment Fail Closed on Environment Drift and Seed After Migration

**Repository:** `/Users/johnhuh619/projects/deployments`.

현재 checkout은 기존 브랜치 `codex/chat-worker-boundaries`이며 `origin/main@b99c897`과 같은 커밋을 가리킨다. 구현 시 이 checkout에서 branch를 바꾸거나 파일을 수정하지 않고, `origin/main` 기반 별도 worktree와 `codex/api-deploy-contract` 브랜치를 만든 뒤 아래 작업을 수행한다.

**Files:**

- Create: `tests/deploy_env_contract.sh`.
- Modify: `scripts/lib.sh`.
- Modify: `scripts/deploy.sh`.
- Modify: `README.md`.

**Interfaces:**

- 다른 서비스의 env file 부재는 기존처럼 허용하지만 `api-svc`의 env file 부재는 배포 전에 실패한다.
- API의 effective environment는 file-owned key와 기존 task definition의 Terraform-managed environment·secret key를 합쳐 검증한다.
- 값은 검증·오류·로그에 출력하지 않는다.
- API 배포는 migration 성공 뒤 통합 seed를 idempotent하게 적재하고 나서 ECS service를 갱신한다.

- [ ] **Step 1: fake env root와 fake AWS 응답을 사용하는 shell 실패 테스트를 작성한다.**

`tests/deploy_env_contract.sh`는 기본 실행에서 임시 디렉터리에 fake `.env`와 fake `aws` executable을 만들고 다음을 검증한다. `--validate-live dev api-svc` mode에서는 `ENV_REPO_DIR`의 실제 file-owned key와 AWS의 현재 task definition managed key만 검사하고 값을 출력하거나 SSM을 변경하지 않는다.

- `dev/api-svc/.env`가 없으면 non-zero와 파일 경로만 반환하는지 검증한다.
- file-owned key 하나가 없거나 빈 값이면 해당 key 이름만 반환하는지 검증한다.
- 기존 task definition에서 managed key 하나가 없으면 해당 key 이름만 반환하는지 검증한다.
- fake secret value가 stdout과 stderr에 나타나지 않는지 검증한다.
- chat·voice처럼 env file이 없는 일반 서비스의 기존 `sync_env_to_ssm` no-op가 유지되는지 검증한다.

- [ ] **Step 2: shell 테스트가 required helper 부재로 실패함을 확인한다.**

Run: `bash tests/deploy_env_contract.sh`.

Expected: `require_api_env_contract`가 없어서 실패한다.

- [ ] **Step 3: key-only validation helper를 구현한다.**

`scripts/lib.sh`에 다음 역할을 가진 함수를 추가한다.

```bash
require_env_file() {
  local env="$1" service="$2" file
  file=$(env_file_of "$env" "$service")
  [ -f "$file" ] || die "필수 env 파일이 없다: $file"
  printf '%s' "$file"
}
```

`require_nonempty_env_keys()`는 `env_keys_of()`와 각 줄의 첫 `=` 뒤 길이를 사용하여 값이 비지 않은지 확인하되 값을 출력하지 않는다. `require_task_definition_keys()`는 `aws ecs describe-task-definition`의 `.containerDefinitions[0].environment[].name`과 `.secrets[].name`만 읽어 required key를 검사한다.

- [ ] **Step 4: API 전용 effective contract를 정확히 정의한다.**

File-owned required key는 Task 13 Step 4의 18개 키다. Task definition이 계속 소유해야 하는 managed key는 다음 세 개다.

```text
POSTGRES_PASSWORD
CHAT_SVC_BASE_URL
CHAT_SVC_INTERNAL_TOKEN
```

`deploy_api()`는 현재 ECS service의 task definition ARN을 `current_taskdef` 변수로 읽고, `require_api_env_contract "$ENVIRONMENT" "$SERVICE" "$current_taskdef"`를 `sync_env_to_ssm`보다 먼저 호출한다. file에 managed key가 있으면 override 위험으로 실패한다. 이후 새 image를 반영한 ARN은 기존 `taskdef` 변수에 저장하여 current와 candidate를 혼동하지 않는다.

- [ ] **Step 5: migration 다음 seed 단계를 추가한다.**

```bash
log "api-svc: 마이그레이션"
run_task_and_wait "$cluster" "$taskdef" "$service" "$netcfg" alembic upgrade head

log "api-svc: 기준 데이터 적재"
run_task_and_wait "$cluster" "$taskdef" "$service" "$netcfg" \
  python -m scripts.seed load

update_service_and_wait "$cluster" "$service" "$taskdef"
```

seed load는 PK가 있는 기존 행을 건너뛰므로 정상 반복 배포에서도 안전하다. `--replace`는 자동 배포에서 사용하지 않는다.

- [ ] **Step 6: 배포 manifest의 source identity가 바뀌지 않았는지 검증한다.**

Run: `yq -r '.source.repo, .image.repository' deployments/dev/api-svc.yaml`.

Expected: 각각 `sm-doki-labs/backend-deprecated`와 `000000000001.dkr.ecr.ap-northeast-2.amazonaws.com/influencer/api-svc`가 출력된다.

- [ ] **Step 7: shell 테스트와 syntax 검사를 통과시킨다.**

Run: `bash -n scripts/lib.sh scripts/deploy.sh tests/deploy_env_contract.sh`.

Expected: shell syntax 오류가 없다.

Run: `bash tests/deploy_env_contract.sh`.

Expected: 모든 fake-value 테스트가 통과하고 fake secret이 출력되지 않는다.

Run: `ENV_REPO_DIR=/Users/johnhuh619/projects/.env bash tests/deploy_env_contract.sh --validate-live dev api-svc`.

Expected: 실제 env file과 현재 ECS task definition의 키 계약이 값 출력 없이 통과한다.

- [ ] **Step 8: README에 API env ownership과 seed 순서를 기록한다.**

README는 `.env/dev/api-svc/.env`가 file-owned 설정을 제공하고, Terraform task definition이 DB password와 chat URL·token을 제공하며, API 배포 순서가 env preflight → SSM sync → task definition → migration → seed → service update임을 명시한다.

- [ ] **Step 9: 배포 변경을 별도 커밋하고 backend merge 전에 main에 반영한다.**

```bash
git add scripts/lib.sh scripts/deploy.sh tests/deploy_env_contract.sh README.md
git commit -m "fix: gate api deploy on complete environment contract"
```

이 커밋은 `deployments/**` manifest를 건드리지 않으므로 merge 자체가 서비스 배포를 일으키지 않는다.

---

### Task 15: Perform the Dev Cold Rebuild and Cross-Service Smoke Test

**Repositories:** `/Users/johnhuh619/projects/backend-deprecated`, `/Users/johnhuh619/projects/.env`, `/Users/johnhuh619/projects/deployments`.

**Deployment scope:** dev only.

**Interfaces:**

- 데이터 계층은 유지하고 API DB schema와 행만 초기화한다.
- ECS app services는 dependent-first로 중단하고 dependency-first로 복구한다.
- gateway는 기존 SSM redeploy 문서를 사용하고 frontend 정적 파일은 마지막에 재배포한다.
- `backend-deprecated/main` merge가 만드는 자동 API 배포는 desired count 0 상태에서 migration과 seed까지만 수행한다.

- [ ] **Step 1: 세 저장소의 release commit과 clean status를 고정한다.**

```bash
git -C /Users/johnhuh619/projects/backend-deprecated status --short
git -C /Users/johnhuh619/projects/.env status --short
git -C /Users/johnhuh619/projects/deployments status --short
```

Expected: 각 release branch가 clean하고, `api-server`의 기존 미추적 계획 파일은 그대로 남아 있지만 release 대상에는 포함되지 않는다.

- [ ] **Step 2: 환경과 배포 변경을 백엔드보다 먼저 main에 반영한다.**

`.env` Task 13 커밋과 `deployments` Task 14 커밋을 각각 review·merge하고 원격 main에 존재하는지 확인한다. 배포 저장소에서 다음 사전검사를 실제 env checkout에 대해 실행한다.

```bash
ENV_REPO_DIR=/Users/johnhuh619/projects/.env \
  bash tests/deploy_env_contract.sh --validate-live dev api-svc
```

Expected: 값 출력 없이 통과한다.

현재 API task definition을 사용한 read-only RunTask에서 `CHAT_SVC_BASE_URL`과 `CHAT_SVC_INTERNAL_TOKEN`을 process environment로만 읽어 다음 다섯 catalog를 조회한다.

```text
lee-seoyeon
park-sera
lee-haeun
han-somin
seo-jian
```

각 catalog의 `characterUid`와 1·2·3번 `chapterUid`가 Task 8의 고정 상수와 일치하고 content verify가 통과해야 한다. RunTask는 token을 출력하지 않고 slug, UID 일치 여부, chapter count만 출력한다. 한 항목이라도 다르면 서비스를 내리지 않고 chat content를 먼저 바로잡는다.

- [ ] **Step 3: 현재 desired count와 rollback digest를 값 파일에 보관한다.**

`/Users/johnhuh619/projects/deployments`에서 다음 서비스 이름과 desired count를 `/tmp/influencer-dev-desired-counts.tsv`에 저장한다.

```text
influencer-dev-api
influencer-dev-chat
influencer-dev-chat-assessment
influencer-dev-chat-generation
influencer-dev-chat-presentation
influencer-dev-voice
```

현재 `deployments/dev/*.yaml`의 revision·digest도 `/tmp/influencer-dev-release-before`에 복사한다. 이 파일들은 로컬 rollback 증적이며 Git에 추가하지 않는다.

- [ ] **Step 4: 사용자 요청을 처리하는 ECS 서비스를 dependent-first 순서로 중단한다.**

다음 순서로 desired count를 0으로 만들고 각 service가 stable해질 때까지 기다린다.

```text
influencer-dev-api
influencer-dev-chat-presentation
influencer-dev-chat-generation
influencer-dev-chat-assessment
influencer-dev-chat
influencer-dev-voice
```

Frontend는 정적 CloudFront 자산이라 compute desired count가 없으며, API와 media 서비스 중단 동안 기능적으로 maintenance 상태가 된다. Gateway는 EC2 SSM 문서가 자체 stop·replace·start를 수행하므로 이 단계에서 임의의 process kill을 하지 않는다.

- [ ] **Step 5: 현재 API task definition으로 API DB를 base까지 내린다.**

`deployments/scripts/lib.sh`의 `network_config_of()`와 `run_task_and_wait()`를 사용하여 desired count 0인 `influencer-dev-api`의 현재 task definition으로 다음 command를 한 번 실행한다.

```bash
alembic downgrade base
```

Expected: API DB의 Alembic 체인과 API-owned table이 제거되고 다른 서비스 DB는 변경되지 않는다. 실패하면 서비스를 0으로 유지하고 원인을 해결한 뒤 같은 단계만 다시 실행한다.

- [ ] **Step 6: 검증된 backend 기능 브랜치를 main에 마지막으로 merge한다.**

Merge 직전 `MIGRATION_TEST_DATABASE_URL`을 설정한 전체 suite와 ARM64 image build 결과를 다시 확인한다. merge 후 backend CI의 test와 publish job, deployments receive PR, dev api deploy workflow가 모두 성공할 때까지 기다린다.

Expected: API desired count가 0이므로 새 task definition의 `alembic upgrade head`와 `python -m scripts.seed load`는 실행되지만 API traffic은 아직 열리지 않는다.

- [ ] **Step 7: DB head와 seed 결과를 서비스 기동 전에 검증한다.**

새 API task definition으로 다음 read-only command를 각각 RunTask로 실행한다.

```bash
alembic current
python -m scripts.seed info
```

Expected: current revision은 `039_character_uid`이고 character 7행, character_chapter 21행이 표시된다. 출력에 secret이나 콘텐츠 본문은 없어야 한다.

- [ ] **Step 8: dependency-first 순서로 서비스 revision을 재적용한다.**

배포 저장소의 `deploy.yml`을 다음 순서로 dev workflow dispatch한다.

```text
gateway
voice-svc
chat-svc
api-svc
frontend
```

Gateway deploy가 `/api/health`를 통과한 뒤 voice를 진행한다. Voice task definition 갱신 후 `/tmp/influencer-dev-desired-counts.tsv`의 원래 desired count를 복구하고 `/api/v1/health`를 통과한 뒤 chat을 진행한다. Chat API와 세 worker의 원래 desired count를 복구하고 `/ready`를 통과한 뒤 API desired count를 복구한다. API `/health`가 통과한 뒤 frontend를 재배포하고 CloudFront `index.html` invalidation 완료를 확인한다.

- [ ] **Step 9: ECS와 gateway health를 확인한다.**

ECS 여섯 서비스의 `runningCount == desiredCount`와 rollout state `COMPLETED`를 확인한다. Gateway 인스턴스의 `GET /api/health`, voice의 `GET /api/v1/health`, chat의 `GET /ready`, API의 `GET /health`가 모두 2xx인지 확인한다.

API health가 열린 직후 SSM의 `/influencer/dev/env/api-svc/ADMIN_PASSWORD`를 command substitution으로만 읽어 `ADMIN_PASSWORD`에 보관하고, 공개 base URL의 `/api/v1/admin/login`으로 `ADMIN_TOKEN`을 발급받는다. 다음 다섯 delegated 캐릭터를 순서대로 동기화한다.

```text
2  lee-seoyeon
4  park-sera
5  lee-haeun
6  han-somin
8  seo-jian
```

각 캐릭터에 `POST /api/v1/admin/characters/{character_id}/chapters/sync`를 호출하고 `synced == 3`인지 확인한다. password와 token을 stdout, shell trace, 파일에 기록하지 않고 성공 직후 두 변수를 unset한다. UID mismatch나 catalog 불일치가 발생하면 공개 smoke로 넘어가지 않고 chat content와 통합 seed의 UID 계약을 수정한다.

- [ ] **Step 10: 공개 API에서 guest와 캐릭터·챕터 계약을 smoke test한다.**

공개 dev base URL은 현재 infra·frontend 설정의 `https://dojm8b6mik8io.cloudfront.net`을 사용한다.

```bash
PUBLIC_BASE_URL=https://dojm8b6mik8io.cloudfront.net
TOKEN=$(curl --fail --silent -X POST \
  -H 'Content-Type: application/json' \
  -d '{}' "$PUBLIC_BASE_URL/api/v1/auth/guest" | jq -r .access_token)
test -n "$TOKEN" && test "$TOKEN" != null
curl --fail --silent -H "Authorization: Bearer $TOKEN" \
  "$PUBLIC_BASE_URL/api/v1/characters" >/tmp/unified-characters.json
curl --fail --silent -H "Authorization: Bearer $TOKEN" \
  "$PUBLIC_BASE_URL/api/v1/characters/2/chapters" >/tmp/unified-chapters.json
jq -e '.items | length > 0' /tmp/unified-characters.json >/dev/null
jq -e '.chapters | length == 3' /tmp/unified-chapters.json >/dev/null
```

Expected: Step 9의 API health와 공개 guest auth, character list, 동기화된 3개 chapter가 모두 통과한다. 임시 응답 파일은 검증 후 삭제한다.

- [ ] **Step 11: 오프닝과 일반 메시지 SSE를 end-to-end smoke test한다.**

```bash
curl --fail --silent --no-buffer -X POST \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{}' \
  "$PUBLIC_BASE_URL/api/v1/conversations/lee-seoyeon/opening:stream" \
  >/tmp/unified-opening.sse
grep -q '^event: accepted' /tmp/unified-opening.sse
grep -q '^event: output_ready' /tmp/unified-opening.sse

curl --fail --silent --no-buffer -X POST \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"clientMessageId":"cold-rebuild-smoke-message-1","userMessage":"안녕"}' \
  "$PUBLIC_BASE_URL/api/v1/conversations/lee-seoyeon/messages:stream" \
  >/tmp/unified-message.sse
grep -q '^event: accepted' /tmp/unified-message.sse
grep -q '^event: output_ready' /tmp/unified-message.sse
```

Expected: 두 스트림 모두 accepted와 output_ready를 반환하고, 오프닝의 공개 terminal에는 `source`가 있으며 일반 메시지 완료 뒤 chat `/finalize` 요청이 API 로그에 한 번 기록된다. 로그 검증은 request ID와 operation만 보고 token·본문은 출력하지 않는다.

- [ ] **Step 12: 재연결·통화·레거시 route를 smoke test한다.**

오프닝과 메시지 응답의 `X-Chat-Turn-Id`를 별도 header 파일로 캡처하고 `GET /turns/{turn_id}/events`에 `Last-Event-ID: 0`을 보내 terminal replay가 되는지 확인한다. 같은 guest token으로 다음도 확인한다.

- `POST /api/v1/conversations/2/calls`가 비동기 call 시작 응답을 반환하는지 확인한다.
- `DELETE /api/v1/me/push-token`이 인증된 기존 계약으로 응답하는지 확인한다.
- `POST /api/v1/trace`가 기존 보안·validation 계약으로 응답하는지 확인한다.
- smoke user 정리가 필요하면 마지막에 `DELETE /api/v1/members/me`를 호출한다.

- [ ] **Step 13: frontend·voice·gateway 상호작용을 수동 smoke test한다.**

Frontend에서 로그인, 캐릭터 목록·검색·탐색, follow·unfollow, chapter 표시, 오프닝, 일반 메시지, 갤러리·쇼츠 조회와 like·unlike, push token 등록·해제, 통화 시작·종료, 회원 탈퇴를 한 번씩 수행한다. 통화 시 frontend가 gateway session을 만들고 voice 요청을 보내며 gateway에서 audio가 재생되고 종료 시 session이 정리되는지 확인한다. 이 검증은 각 서비스의 기존 계약을 사용하고 저장소 코드는 수정하지 않는다.

- [ ] **Step 14: feature flag rollback을 검증한다.**

API env에서 `CHAT_OPENING_STREAM_ENABLED=false`를 적용하면 opening POST만 404가 되고 메시지 POST와 기존 turn GET이 유지되는지 확인한다. 다시 true로 복구한 뒤 `CHAT_STREAM_ENABLED=false`를 적용하면 신규 message POST가 404가 되지만 기존 동기식 message API와 이미 존재하는 turn GET이 유지되는지 확인한다. 검증 후 두 flag를 true로 복구하고 API를 재배포한다.

- [ ] **Step 15: 실패 시 rollback 경로를 적용한다.**

애플리케이션 실패이고 039 DB가 정상이라면 `/tmp/influencer-dev-release-before`의 이전 digest로 API manifest를 되돌리고 desired count를 복구한다. 이전 image가 새 seed와 동작하지 않으면 서비스를 0으로 유지하고 039 migration 파일을 포함한 통합 image로 `alembic downgrade 035_character_handle_slug`를 실행한 다음 이전 image와 기존 033 seed bundle을 사용한다. DB 행은 테스트 데이터이므로 복원하지 않는다. 다른 서비스는 각 manifest의 이전 digest·revision으로 독립 rollback한다.

- [ ] **Step 16: 최종 상태를 확인하고 임시 secret-bearing shell state를 제거한다.**

모든 manifest가 의도한 revision·digest를 가리키고, ECS desired count가 Step 3의 값으로 복구되었으며, health와 smoke가 모두 통과했는지 확인한다. shell의 `TOKEN`을 unset하고 `/tmp/unified-characters.json`, `/tmp/unified-chapters.json`, `/tmp/unified-opening.sse`, `/tmp/unified-message.sse`를 삭제한다. desired count와 pre-release manifest 증적은 rollback 관찰 기간이 끝난 뒤 삭제한다.

## Final Verification Matrix

| 검증 대상 | 명령 또는 증적 | 성공 기준 |
|---|---|---|
| 레거시 API 보존 | `uv run pytest -q tests/test_api_surface_contract.py` | 기존 경로 전부와 신규 세 경로만 존재한다. |
| 스트림 상태 기계 | chat stream·opening 집중 pytest | message와 opening의 attempt·operation·recovery가 통과한다. |
| finalize 합성 | integration pytest와 dev request-ID 로그 | message만 정확히 한 번 finalize되고 opening은 finalize되지 않는다. |
| 스키마 | `uv run alembic heads`와 PostgreSQL migration tests | 단일 head `039_character_uid`가 확인된다. |
| seed | PostgreSQL roundtrip test와 dev seed info | character 7행과 chapter 21행이 멱등 적재된다. |
| 레거시 캐릭터 기능 | profile·call·stage·push·delete·logging tests | 기준 저장소 전용 기능이 모두 유지된다. |
| 환경 계약 | deployments shell test | 값 노출 없이 file-owned·managed key가 완전하다. |
| 이미지 | ARM64 Docker build·inspect | production CMD와 migration·seed 포함이 확인된다. |
| 서비스 health | gateway·voice·chat·API probe | 모든 probe가 2xx이고 ECS rollout이 완료된다. |
| 사용자 흐름 | guest·chapter·opening·message·reconnect·call smoke | 서비스 간 end-to-end 흐름이 성공한다. |

## Completion Criteria

- `backend-deprecated`만으로 test, image build, migration, seed, API deploy가 가능해야 한다.
- `api-server/dev`의 공여 기능이 회귀 테스트와 함께 생존 저장소에 존재해야 한다.
- 기준 저장소 전용 기능과 전체 공개 route가 제거되지 않아야 한다.
- API DB는 039 단일 head와 통합 seed로 재구축되어야 한다.
- `.env/dev/api-svc/.env`와 Terraform-managed secret ownership이 충돌하지 않아야 한다.
- dev gateway, voice, chat, API, frontend가 dependency-first 순서로 다시 올라오고 health·smoke가 통과해야 한다.
- 완료 후 `api-server`는 배포 source로 참조되지 않아야 하며, 삭제 여부는 별도 승인 작업으로 남겨야 한다.
