# Backend API Server Lean Consolidation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `api-server/dev`의 opening·character UID·chapter 기능을 `backend-deprecated`에 합치고, 빈 API DB와 통합 seed로 dev를 다시 올릴 수 있는 단일 `api-svc`를 만든다.

**Architecture:** `backend-deprecated`를 생존 코드와 배포 소스로 유지하고 공급 기능만 도메인 단위로 이식한다. 완료된 message stream 기반 위에 opening을 합성하고, character/chapter 최종 스키마는 한 migration으로 만들며, 운영용 무중단·데이터 이관·광범위한 배포 hardening은 제외한다.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 16, pytest, httpx, Bash, Docker, AWS ECS.

**Spec:** `docs/superpowers/specs/2026-08-30-backend-api-server-consolidation-design.md`

## Global Constraints

- 최종 코드와 Git 이력은 `backend-deprecated`를 기준으로 한다.
- 기능 공급 기준은 `api-server@953a081`의 `backend2`다.
- 기존 `/api/v1` route, 통화·finalize·stage·푸시·미디어 기능을 삭제하지 않는다.
- API DB 행은 보존하지 않으며 `chat-svc`, `voice-svc`, `streaming-gateway` DB는 초기화하지 않는다.
- 외부 서비스 이름은 `api-svc`, backend port는 `8000`, 최종 Alembic head는 `038_character_catalog`이다.
- message와 opening의 신규 admission flag 기본값은 모두 `false`다.
- 통합 seed는 character 7개와 character당 chapter slot 3개, 총 21개를 만든다.
- 실제 secret 값은 터미널 출력, 테스트 failure, Git diff와 문서에 노출하지 않는다.
- 무중단 전환, 이중 쓰기, 과거 데이터 변환, fake AWS harness와 exhaustive UI smoke는 구현하지 않는다.
- 실제 dev 중단, DB reset, 원격 push·merge와 image 발행은 실행 직전 사용자 승인을 다시 받는다.

---

## Completed Baseline

다음 작업은 구현과 검토가 끝났거나, 구현이 끝나 최종 독립 검토만 남았다.

- Task 1은 `640d58e`에서 기존 API surface를 고정했고 review가 clean이다.
- Task 2는 `1c19c84`까지 `036_chat_stream_attempt`와 안전한 migration fixture를 만들었고 review가 clean이다.
- Task 3은 `2f9a058`에서 attempt-aware message SSE를 구현했다. 집중 테스트 136개와 migration을 마지막에 둔 전체 테스트 402개가 통과했다. Task 4 시작 시 독립 review와 Alembic logger 격리를 끝낸다.

## File Map

### Stream and opening

- `alembic/env.py`는 migration이 애플리케이션 logger를 끄지 않게 한다.
- `alembic/versions/037_chat_stream_operation.py`는 message와 opening identity를 추가한다.
- `app/api/routes/conversation_stream.py`는 두 POST route와 공통 relay를 소유한다.
- `app/api/schemas/chat_stream.py`는 opening request의 좁은 입력 계약을 소유한다.
- `app/services/chat_stream/{types,ledger,sse,upstream,persistence,recovery}.py`는 operation-aware 상태 기계를 소유한다.

### Character catalog

- `alembic/versions/038_character_catalog.py`는 character UID와 chapter 최종 스키마를 한 번에 만든다.
- `app/models/character/{character,character_chapter}.py`는 identity와 slot ORM을 소유한다.
- `app/services/character/{ledger,chapter_sync}.py`는 UID 발급과 catalog 검증·적용을 소유한다.
- `app/api/routes/{admin,characters}.py`와 schemas는 관리·공개 계약을 소유한다.

### Seed and release

- `data/seed/content.json`은 기존 제품 콘텐츠에 7개 character UID와 21개 slot을 더한 정본이다.
- `scripts/seed.py`는 UUID decode와 멱등 적재를 소유한다.
- `.github/workflows/ci.yml`은 실제 PostgreSQL migration·seed 검증을 release gate로 실행한다.
- `.env.example`과 `README.md`는 통합 runtime의 최소 실행 계약을 설명한다.

### Deployment wiring

- `/Users/johnhuh619/projects/.env/dev/api-svc/.env`는 파일 소유 dev 설정을 제공한다.
- `/Users/johnhuh619/projects/deployments/scripts/deploy.sh`는 migration → seed → service update 순서를 실행한다.

## Dependency Order

```text
Task 4 opening stream
        │
        ├─────────────┐
        ▼             ▼
Task 5 catalog    Task 6 seed/release
        │             ▲
        └─────────────┘
              │
              ▼
Task 7 env/deploy wiring
              │
              ▼
Task 8 cold rebuild/smoke
```

---

### Task 4: Finalize the Stream Foundation and Add Opening

**Repository:** `/Users/johnhuh619/projects/backend-deprecated/.worktrees/backend-api-consolidation`.

**Donor reference:** `/Users/johnhuh619/projects/api-server/backend2` at `824da22`, composed onto the already-ported `05c31c1` message behavior.

**Files:**

- Create: `alembic/versions/037_chat_stream_operation.py`.
- Create: `tests/migrations/test_chat_stream_operation_migration.py`.
- Create: `tests/migrations/test_alembic_logging.py`.
- Create: `tests/test_opening_stream.py`.
- Modify: `alembic/env.py`.
- Modify: `app/config.py` and `.env.example`.
- Modify: `app/api/schemas/chat_stream.py`.
- Modify: `app/models/chatting/chat_stream_turn.py`.
- Modify: `app/api/routes/conversation_stream.py`.
- Modify: `app/services/chat_stream/types.py`.
- Modify: `app/services/chat_stream/ledger.py`.
- Modify: `app/services/chat_stream/sse.py`.
- Modify: `app/services/chat_stream/upstream.py`.
- Modify: `app/services/chat_stream/persistence.py`.
- Modify: `app/services/chat_stream/recovery.py`.
- Modify: focused stream, conversation and call regression tests.

**Interfaces:**

- `StreamOperationKind`은 `MESSAGE = "message"`, `OPENING = "opening"`만 제공한다.
- `OpeningStreamRequest`는 선택적인 `ttsClientId`만 허용한다.
- `_opening_client_message_id(run_id: str) -> str`는 `opening:`과 SHA-256 lowercase hex를 반환한다.
- `ChatSvcUpstream.open_opening()`은 `/v1/runs/{run_id}/opening:stream`에 `clientMessageId`와 선택적 `ttsClientId`만 보낸다.
- `persist_terminal()`은 opening이면 user history를 만들지 않고 character history만 exactly-once로 만든다.
- message만 `chat_svc.schedule_finalize()`를 호출한다.

- [ ] **Step 1: Task 3의 독립 review를 완료한다.**

Review 범위는 `1c19c84..2f9a058`이며 다음 invariants를 확인한다.

```text
accepted가 response start 전에 commit된다.
terminal history와 ledger 상태가 같은 transaction에 기록된다.
worker attempt만 recovery 대상이다.
upstream body, token과 private field가 public frame이나 log에 나오지 않는다.
message output_ready만 finalize를 예약한다.
```

Finding이 있으면 같은 Task 안에서 최대 다섯 번까지 수정·재검토하고, open finding이 0일 때만 다음 단계로 간다.

- [ ] **Step 2: Alembic logger와 opening acceptance 실패 테스트를 작성한다.**

`tests/migrations/test_alembic_logging.py`는 migration 전에 활성화한 logger가 upgrade 뒤에도 활성인지 확인한다.

```python
def test_alembic_upgrade_keeps_existing_loggers_enabled(migration_db):
    logger = logging.getLogger("dokilabs.migration-order")
    logger.disabled = False
    _upgrade("036_chat_stream_attempt")
    assert logger.disabled is False
```

`tests/test_opening_stream.py`에는 다음 핵심 사례만 이식한다.

```text
opening request가 message, clientMessageId와 stage를 거부한다.
run ID가 같으면 결정론적 client ID가 같고 공백을 포함한 opaque ID는 다른 digest를 만든다.
upstream opening body에 userMessage가 없다.
turnNo 0과 generated|fallback|pinned source만 허용한다.
accepted 뒤 output_ready가 canonical SSE와 character-only history를 만든다.
완료된 message 뒤 늦은 opening은 history를 중복 생성하지 않는다.
opening은 finalize를 예약하지 않고 message는 기존대로 예약한다.
owned opening replay는 opening flag가 false여도 동작한다.
```

- [ ] **Step 3: 새 테스트가 현재 구현에서 실패하는지 확인한다.**

Run:

```bash
MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres \
uv run pytest -q tests/migrations/test_alembic_logging.py \
  tests/migrations/test_chat_stream_operation_migration.py \
  tests/test_opening_stream.py
```

Expected: 기존 logger가 disabled되고, revision 037·opening schema·route가 없어 실패한다.

- [ ] **Step 4: logger 격리와 revision 037을 구현한다.**

`alembic/env.py`는 기존 logger를 보존한다.

```python
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)
```

`037_chat_stream_operation.py`의 핵심은 다음과 같다.

```python
revision = "037_chat_stream_operation"
down_revision = "036_chat_stream_attempt"

op.add_column(
    "chat_stream_turn",
    sa.Column("operation_kind", sa.String(16), nullable=False, server_default="message"),
)
op.create_check_constraint(
    "ck_chat_stream_turn_operation_kind",
    "chat_stream_turn",
    "operation_kind IN ('message','opening')",
)
op.create_index(
    "ix_chat_stream_turn_run_operation_status",
    "chat_stream_turn",
    ["chat_svc_run_id", "operation_kind", "status"],
)
```

Downgrade는 index, constraint, column 순서로 제거한다.

- [ ] **Step 5: operation identity와 opening protocol을 구현한다.**

`ChatStreamTurn.operation_kind`는 Python과 server 기본값이 모두 message다. `ChatStreamLedger.admit()`과 `lookup()`은 operation을 비교하고 다른 operation 재사용을 `ClientMessageIdReused`로 바꾼다.

```python
class OpeningStreamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    tts_client_id: str | None = Field(
        default=None, alias="ttsClientId", min_length=1, max_length=255
    )
```

`RelayContractState.operation_kind`에 따라 message는 양수 turn, opening은 turn 0과 유효 source를 검사한다. `open_opening()`은 내부 생성 `X-User-Id`, `X-RQC-Internal-Token`만 사용한다.

- [ ] **Step 6: opening persistence와 공통 route를 합성한다.**

다음 donor 함수 경계를 그대로 유지하면서 survivor의 call/finalize hook을 보존한다.

```text
_turn_binding
_relay_state_for
_opening_client_message_id
_admit_opening
_prepare_post_stream
_relay_post_stream
_managed_response
stream_opening
```

Finalize 조건은 정확히 다음과 같다.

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

`CHAT_OPENING_STREAM_ENABLED`의 Pydantic field와 `.env.example` 기본값 `false`를 추가한다.

- [ ] **Step 7: opening과 survivor 회귀 테스트를 통과시킨다.**

Run:

```bash
MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres \
uv run pytest -q tests/migrations/test_alembic_logging.py \
  tests/migrations/test_chat_stream_operation_migration.py \
  tests/test_chat_stream_ledger.py tests/test_chat_stream_sse.py \
  tests/test_chat_stream_upstream.py tests/test_chat_stream_persistence.py \
  tests/test_chat_stream_recovery.py tests/test_conversation_stream_api.py \
  tests/test_conversation_stream_concurrency.py \
  tests/test_conversation_stream_integration.py tests/test_opening_stream.py \
  tests/routes/test_conversations_api.py tests/services/test_chat_svc.py
```

Expected: operation migration, message, opening, reconnect, call start/end와 finalize 회귀가 모두 통과한다.

- [ ] **Step 8: Task 4를 커밋하고 독립 review를 통과시킨다.**

```bash
git add alembic app .env.example tests
git commit -m "feat: add recoverable opening streams"
```

Review는 `2f9a058..HEAD`에서 spec 준수와 기존 message/call 보존을 각각 확인하고 open finding 0을 요구한다.

---

### Task 5: Add the Final Character and Chapter Catalog

**Repository:** `/Users/johnhuh619/projects/backend-deprecated/.worktrees/backend-api-consolidation`.

**Donor reference:** `/Users/johnhuh619/projects/api-server/backend2` commits `6920307..953a081`.

**Files:**

- Create: `alembic/versions/038_character_catalog.py`.
- Create: `app/models/character/character_chapter.py`.
- Create: `app/services/character/chapter_sync.py`.
- Create: `app/api/schemas/chapter.py`.
- Create: `tests/migrations/test_character_catalog_migration.py`.
- Create: `tests/test_character_chapter_model.py`.
- Create: `tests/test_character_chapter_sync.py`.
- Create: `tests/test_character_chapter_api.py`.
- Modify: model exports, `character.py`, character ledger, admin/public routes and schemas.
- Modify: `tests/test_character_ledger.py`, admin tests, API surface and visibility regressions.

**Interfaces:**

- `Character.character_uid`와 `CharacterChapter.chapter_uid`는 `uuid.UUID`, non-null, unique다.
- `create_character()`는 한 character row와 1·2·3번 slot을 같은 transaction에 만든다.
- `parse_chapters(payload)`는 character UID와 정확한 3개 chapter identity를 검증한다.
- `apply_chapters()`는 slot PK·UID를 유지하고 catalog content만 갱신한다.
- `POST /api/v1/admin/characters/{id}/chapters/sync`는 같은 검증을 사용해 atomic하게 갱신한다.
- `GET /api/v1/characters/{id}/chapters`는 활성 캐릭터의 동기화된 chapter와 chapter UID를 반환한다.

- [ ] **Step 1: 최종 스키마와 핵심 기능 실패 테스트를 작성한다.**

Migration 테스트는 빈 037 DB를 038로 올려 다음 최종 컬럼과 constraint를 확인한다.

```text
character.character_uid UUID NOT NULL UNIQUE
character_chapter.id BIGINT PK
character_chapter.chapter_uid UUID NOT NULL UNIQUE
character_chapter.character_id BIGINT NOT NULL FK character(id) ON DELETE CASCADE
character_chapter.number SMALLINT NOT NULL
chat_chapter_id/title/goal/turn_limit/revision/synced_at nullable
unique(character_id, number)
unique(character_id, chat_chapter_id)
number >= 1
turn_limit IS NULL OR turn_limit >= 1
```

서비스와 API 테스트는 정확히 다음을 고정한다.

```text
character 생성 시 서로 다른 UUID slot 3개가 생긴다.
catalog character UID 또는 chapter UID mismatch는 아무 row도 바꾸지 않는다.
정상 catalog는 기존 slot identity를 유지하고 content를 채운다.
activation과 explicit sync가 같은 validation을 사용한다.
admin 응답은 characterUid와 chapterSlots를 제공한다.
public chapter 응답은 chapterUid를 제공하고 기존 public character 응답 형태는 유지한다.
비활성 character의 chapter route는 404다.
기존 callEnabled, stage와 모든 route union은 유지된다.
```

- [ ] **Step 2: 새 테스트의 RED를 확인한다.**

Run:

```bash
MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres \
uv run pytest -q tests/migrations/test_character_catalog_migration.py \
  tests/test_character_chapter_model.py tests/test_character_chapter_sync.py \
  tests/test_character_chapter_api.py tests/test_character_ledger.py
```

Expected: revision 038, model, sync service와 chapter route가 없어 실패한다.

- [ ] **Step 3: revision 038과 ORM을 최종 형태로 한 번에 구현한다.**

```python
revision = "038_character_catalog"
down_revision = "037_chat_stream_operation"

op.add_column("character", sa.Column("character_uid", sa.Uuid(), nullable=False))
op.create_unique_constraint("uq_character_uid", "character", ["character_uid"])
op.create_table(
    "character_chapter",
    sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
    sa.Column("chapter_uid", sa.Uuid(), nullable=False),
    sa.Column("character_id", sa.BigInteger(),
              sa.ForeignKey("character.id", ondelete="CASCADE"), nullable=False),
    sa.Column("number", sa.SmallInteger(), nullable=False),
    sa.Column("chat_chapter_id", sa.String(200)),
    sa.Column("title", sa.String(200)),
    sa.Column("goal", sa.Text()),
    sa.Column("turn_limit", sa.SmallInteger()),
    sa.Column("chat_chapter_revision", sa.String(200)),
    sa.Column("synced_at", sa.DateTime(timezone=True)),
    sa.UniqueConstraint("chapter_uid", name="uq_character_chapter_uid"),
    sa.UniqueConstraint("character_id", "number", name="uq_character_chapter_number"),
    sa.UniqueConstraint("character_id", "chat_chapter_id", name="uq_character_chapter_chat_id"),
    sa.CheckConstraint("number >= 1", name="ck_character_chapter_number"),
    sa.CheckConstraint("turn_limit IS NULL OR turn_limit >= 1",
                       name="ck_character_chapter_turn_limit"),
)
```

이 migration은 콜드 rebuild 전용이므로 과거 character backfill과 중간 non-null content 모델을 만들지 않는다. Downgrade는 chapter table과 character UID constraint/column만 제거한다.

- [ ] **Step 4: UID 발급과 chapter model을 구현한다.**

```python
character_uid: Mapped[uuid.UUID] = mapped_column(
    Uuid(as_uuid=True), nullable=False, unique=True, default=uuid.uuid4
)

for number in (1, 2, 3):
    db.add(CharacterChapter(character_id=row.id, number=number))
```

`CharacterChapter`는 donor 최종 model의 nullable content와 UUID defaults를 사용한다. `app.models.character`와 `app.models` import graph에 등록한다. Survivor의 `call_enabled`, `is_active`, `chat_character_id`와 모든 relationship은 그대로 둔다.

- [ ] **Step 5: catalog 검증·적용 서비스를 이식한다.**

`chapter_sync.py`는 `parse_chapters(payload: dict) -> ParsedCatalog`,
`apply_chapters(db: AsyncSession, character_id: int, character_uid: str,
parsed: ParsedCatalog) -> SyncResult`, `list_chapters(db: AsyncSession,
character_id: int) -> list[CharacterChapter]` 경계를 제공한다.

Expected entry stage는 `{1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}`다. `apply_chapters()`는 모든 identity 검증을 마친 뒤 content를 수정하며 commit하지 않는다. Route가 activation flag와 chapter content를 한 번에 commit한다.

- [ ] **Step 6: 관리·공개 API를 survivor route에 합성한다.**

관리 응답 필드는 다음 alias를 사용한다.

```python
character_uid: uuid.UUID = Field(serialization_alias="characterUid")
chapter_slots: list[AdminChapterSlotResponse] = Field(
    default_factory=list, serialization_alias="chapterSlots"
)
```

공개 chapter item은 `number`, `chapterUid`, `chatChapterId`, `title`, `goal`, `turnLimit`만 제공한다. `admin.py`에는 donor의 `_admin_character_response`, `_sync_chapters_or_raise`, `_require_activation_allowed`와 sync route를 합성하되 survivor의 나머지 관리자 media/action/clip route를 삭제하거나 교체하지 않는다.

- [ ] **Step 7: catalog와 기존 제품 회귀를 통과시킨다.**

Run:

```bash
MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres \
uv run pytest -q tests/migrations/test_character_catalog_migration.py \
  tests/test_character_chapter_model.py tests/test_character_chapter_sync.py \
  tests/test_character_chapter_api.py tests/test_character_ledger.py \
  tests/test_api_surface_contract.py tests/routes/test_admin.py \
  tests/routes/test_character_profile.py tests/routes/test_characters_list.py \
  tests/routes/test_call_videos.py tests/routes/test_clips.py \
  tests/routes/test_explore.py tests/routes/test_gallery_api.py \
  tests/routes/test_shorts_api.py
```

Expected: UID, chapter, activation rollback, visibility와 기존 대표 제품 route가 모두 통과한다.

- [ ] **Step 8: Task 5를 커밋하고 독립 review를 통과시킨다.**

```bash
git add alembic app tests
git commit -m "feat: add character and chapter identity catalog"
```

Review는 donor 기능 누락과 survivor 기능 삭제를 별도로 확인하고 open finding 0을 요구한다.

---

### Task 6: Build the Unified Seed and Backend Release Gate

**Repository:** `/Users/johnhuh619/projects/backend-deprecated/.worktrees/backend-api-consolidation`.

**Files:**

- Modify: `scripts/seed.py`.
- Modify: `data/seed/content.json`.
- Create: `tests/test_seed_bundle_contract.py`.
- Create: `tests/migrations/test_seed_roundtrip.py`.
- Modify: `.github/workflows/ci.yml`, `.env.example`, `README.md`.

**Interfaces:**

- Bundle revision은 `038_character_catalog`이다.
- Existing content tables와 row PK는 유지한다.
- `SEED_TABLES`는 `character` 다음에 `character_chapter`를 포함한다.
- 문자열 UUID는 SQLAlchemy `Uuid` column에 `uuid.UUID`로 decode한다.
- 실제 PostgreSQL에서 load를 두 번 실행해도 7 character와 21 slot identity가 바뀌지 않는다.

- [ ] **Step 1: seed 실패 테스트를 작성한다.**

고정 canonical handle은 다음과 같다.

```python
EXPECTED_HANDLES = {
    2: "lee-seoyeon", 3: "yui", 4: "park-sera", 5: "lee-haeun",
    6: "han-somin", 7: "daeun", 8: "seo-jian",
}
```

다섯 donor character와 15 chapter UUID는 `api-server/backend2/alembic/versions/035_character_uid.py`의 `FIXED_UIDS`, `FIXED_CHAPTER_UIDS`와 정확히 같아야 한다. 추가 두 캐릭터는 다음 고정값을 사용한다.

```python
EXPECTED_NONDELEGATED_UIDS = {
    "yui": "ca032208-a974-58be-943f-c649315bea1d",
    "daeun": "4f2bfbbb-5ddb-5377-8e7d-898f56c731ec",
}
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

- [ ] **Step 2: 현재 bundle에서 RED를 확인한다.**

Run: `uv run pytest -q tests/test_seed_bundle_contract.py`.

Expected: bundle revision, UID와 chapter table 검사가 실패한다.

- [ ] **Step 3: seed loader와 bundle을 최소 변경한다.**

`_decode()`에 UUID 처리를 추가한다.

```python
if isinstance(kind, Uuid):
    return uuid.UUID(value)
```

Bundle은 기존 content를 재수출하지 않고 다음 필드만 기계적으로 변경한다.

```text
alembic_revision = 038_character_catalog
character columns에 character_uid와 is_active 추가
7개 handle과 chat_character_id를 canonical 값으로 정규화
character_chapter table과 21개 빈 slot 추가
slot id = (character_id - 2) * 3 + number
```

다섯 canonical character만 `chat_character_id`를 canonical handle로 두고 `yui`, `daeun`은 NULL로 둔다. 일곱 character의 `is_active`는 기존 테스트 노출을 보존하도록 true다.

- [ ] **Step 4: 실제 PostgreSQL idempotency test를 구현한다.**

`tests/migrations/test_seed_roundtrip.py`는 migration fixture의 임시 DB에 다음 순서를 실행한다.

```python
_upgrade("head")
assert cmd_load(DEFAULT_PATH, replace=False, dry_run=False) == 0
first = read_character_and_chapter_identity_sets(migration_db)
assert len(first.characters) == 7
assert len(first.chapters) == 21
assert cmd_load(DEFAULT_PATH, replace=False, dry_run=False) == 0
assert read_character_and_chapter_identity_sets(migration_db) == first
```

- [ ] **Step 5: CI와 문서를 최소 runtime 계약에 맞춘다.**

CI test job에 PostgreSQL 16 service와 다음 env를 추가한다.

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
      --health-interval 5s --health-timeout 5s --health-retries 10
env:
  MIGRATION_TEST_DATABASE_URL: postgresql://postgres:postgres@127.0.0.1:5432/postgres
```

README는 이 저장소가 유일한 `api-svc` source이며 실행 순서가 `alembic upgrade head` 다음 `python -m scripts.seed load`라고 명시한다. `.env.example`에는 `CHAT_OPENING_STREAM_ENABLED=false`를 포함한 stream 설정을 유지한다.

- [ ] **Step 6: 기본 순서의 전체 backend 검증을 실행한다.**

Run:

```bash
MIGRATION_TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:55439/postgres \
uv run pytest -q
uv run alembic heads
git diff --check
uv run python -m compileall -q app tests scripts
python scripts/sync-agent-skills --check
```

Expected: 전체 suite가 순서 workaround 없이 통과하고 Alembic은 `038_character_catalog (head)` 한 줄만 출력한다.

- [ ] **Step 7: production image를 build하고 내용물을 검사한다.**

```bash
docker build --platform linux/arm64 -t api-svc:consolidated .
docker run --rm --entrypoint sh api-svc:consolidated -c \
  'test -f alembic/versions/038_character_catalog.py && \
   test -f scripts/seed.py && test -f data/seed/content.json'
docker inspect api-svc:consolidated --format '{{json .Config.Cmd}}'
```

Expected: 파일 검사가 성공하고 command는 reload 없는 uvicorn이다.

- [ ] **Step 8: Task 6을 커밋하고 backend 전체 review를 통과시킨다.**

```bash
git add scripts/seed.py data/seed/content.json tests \
  .github/workflows/ci.yml .env.example README.md
git commit -m "feat: seed and verify the consolidated api"
```

Review 범위는 `8843d64..HEAD`이며 spec coverage, route 삭제 여부, migration 선형성, secret 노출과 전체 test evidence를 확인한다.

---

### Task 7: Wire the Environment and Deployment Seed Step

**Repositories:** `/Users/johnhuh619/projects/.env`와 `/Users/johnhuh619/projects/deployments`의 전용 `codex/` worktree.

**Files:**

- Move: `.env/backend/.env` → `.env/dev/api-svc/.env`.
- Modify: `deployments/scripts/deploy.sh`.
- Create: `deployments/tests/api_seed_order.sh`.
- Modify: `deployments/README.md`의 API 배포 순서 한 줄만 수정한다.

**Interfaces:**

- 배포 코드의 `env_file_of dev api-svc` 결과와 실제 파일 경로가 일치한다.
- 파일에는 `POSTGRES_PASSWORD`, `CHAT_SVC_BASE_URL`, `CHAT_SVC_INTERNAL_TOKEN`이 없다.
- API 배포 순서는 migration, seed, service update다.
- 다른 서비스의 env와 배포 함수는 바뀌지 않는다.

- [ ] **Step 1: 두 저장소의 clean baseline과 전용 worktree를 만든다.**

```bash
git -C /Users/johnhuh619/projects/.env status --short
git -C /Users/johnhuh619/projects/deployments status --short
git -C /Users/johnhuh619/projects/.env worktree add \
  /Users/johnhuh619/projects/.env-api-consolidation \
  -b codex/api-svc-env-layout main
git -C /Users/johnhuh619/projects/deployments worktree add \
  /Users/johnhuh619/projects/deployments-api-consolidation \
  -b codex/api-seed-deploy main
```

Expected: 기존 checkout은 수정되지 않고 두 worktree가 생성된다.

- [ ] **Step 2: 값 없이 기존 env key 집합을 검사한다.**

```bash
sed -n 's/^\([A-Za-z_][A-Za-z0-9_]*\)=.*/\1/p' backend/.env | sort
```

Expected: key 이름만 출력되며 `AuthKey_66K5JJ88S4.p8`와 `image-pipeline`은 건드리지 않는다.

- [ ] **Step 3: env 파일을 이동하고 소유권 충돌을 제거한다.**

파일을 `dev/api-svc/.env`로 이동하고 다음 file-owned 값을 idempotent하게 추가한다.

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

`POSTGRES_PASSWORD`, `CHAT_SVC_BASE_URL`, `CHAT_SVC_INTERNAL_TOKEN` 줄은 제거한다. 이 변환은 값을 stdout/stderr에 출력하지 않으며 다른 key, 주석과 빈 줄을 그대로 보존한다.

- [ ] **Step 4: key-only env 계약을 확인한다.**

Required file keys는 다음과 같다.

```text
DEBUG POSTGRES_HOST POSTGRES_PORT POSTGRES_USER POSTGRES_DB JWT_SECRET
ALLOWED_HOSTS CORS_ORIGINS CHAT_STREAM_ENABLED CHAT_OPENING_STREAM_ENABLED
CHAT_STREAM_RECOVERY_TIMEOUT_SECONDS CHAT_STREAM_RECOVERY_RETRY_SECONDS
CHAT_STREAM_MAX_FRAME_BYTES CHAT_STREAM_SHUTDOWN_GRACE_SECONDS
CHAT_STREAM_MAX_CONCURRENT_STREAMS CHAT_STREAM_MAX_CONCURRENT_RECOVERIES
CHAT_STREAM_HTTP_MAX_CONNECTIONS CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS
```

검사는 missing·duplicate key 이름만 출력하고 성공 시 아무 값도 출력하지 않는다. `git status --short`와 `git diff --name-status`만 확인하며 content diff는 출력하지 않는다.

- [ ] **Step 5: deployment seed order 실패 테스트를 작성한다.**

`tests/api_seed_order.sh`는 `scripts/deploy.sh`를 source한 뒤 외부 AWS 경계 함수만 test double로
바꾸고 `deploy_api`를 실제 실행한다. `run_task_and_wait`와 `update_service_and_wait`가 기록한
관찰 가능한 호출은 정확히 다음 순서여야 한다.

```text
run:alembic upgrade head
run:python -m scripts.seed load
update
```

`env_get`, `ecs_service_name`, `image_ref`, `sync_env_to_ssm`,
`register_task_definition`, `network_config_of`는 고정된 비밀 아닌 fixture를 반환한다. 테스트는
source text나 line number를 grep하지 않는다.

Run: `bash tests/api_seed_order.sh`.

Expected: seed command가 없어 실패한다.

- [ ] **Step 6: API deploy에 seed 한 줄을 추가한다.**

```bash
log "api-svc: 마이그레이션"
run_task_and_wait "$cluster" "$taskdef" "$service" "$netcfg" alembic upgrade head

log "api-svc: 기준 데이터 적재"
run_task_and_wait "$cluster" "$taskdef" "$service" "$netcfg" \
  python -m scripts.seed load

update_service_and_wait "$cluster" "$service" "$taskdef"
```

`sync_env_to_ssm`, task definition 등록과 다른 서비스 배포 함수는 수정하지 않는다.

- [ ] **Step 7: 두 저장소를 검증하고 각각 커밋한다.**

```bash
bash -n scripts/lib.sh scripts/deploy.sh tests/api_seed_order.sh
bash tests/api_seed_order.sh
yq -r '.source.repo, .image.repository' deployments/dev/api-svc.yaml
```

Expected: source는 `sm-doki-labs/backend-deprecated`, image는 기존 API ECR이며 shell 검사가 통과한다.

```bash
git add -A -- backend dev/api-svc
git commit -m "chore: align dev api environment layout"

git add scripts/deploy.sh tests/api_seed_order.sh README.md
git commit -m "feat: seed api data before service update"
```

- [ ] **Step 8: 각 커밋을 독립 review하고 backend와 함께 release candidate로 묶는다.**

Env review는 값 노출 없이 파일 경로·key 소유권만 확인한다. Deployment review는 API 함수 외 변경과 명령 순서를 확인한다. 세 저장소 모두 open finding 0이어야 Task 8로 간다.

---

### Task 8: Perform the Dev Cold Rebuild and Core Smoke Test

**Repositories:** reviewed backend, `.env`, `deployments` release candidates.

**Important:** 이 Task는 원격 merge·image publish·서비스 중단·DB 파괴를 포함한다. Step 1의 read-only preflight가 끝난 뒤 Step 2에서 사용자에게 정확한 대상과 명령을 제시하고 승인받기 전에는 Step 3 이후를 실행하지 않는다.

**Files:** 이 Task는 검증된 source와 deployment manifests 외에 새 코드를 만들지 않는다.

- [ ] **Step 1: read-only release preflight를 수행한다.**

```bash
git status --short --branch
git log --oneline --decorate -8
aws sts get-caller-identity
SERVICE_COUNTS_TSV="${TMPDIR:-/tmp}/influencer-dev-pre-rebuild-counts.tsv"
umask 077
aws ecs describe-services --cluster influencer-dev \
  --services influencer-dev-api influencer-dev-chat influencer-dev-voice \
  influencer-dev-chat-assessment influencer-dev-chat-presentation \
  --query 'services[].[serviceName,desiredCount]' --output text \
  | LC_ALL=C sort > "$SERVICE_COUNTS_TSV"

test "$(wc -l < "$SERVICE_COUNTS_TSV" | tr -d ' ')" -eq 5
for service in \
  influencer-dev-api influencer-dev-chat influencer-dev-voice \
  influencer-dev-chat-assessment influencer-dev-chat-presentation
do
  test "$(awk -F '\t' -v service="$service" '$1 == service { count++ } END { print count + 0 }' \
    "$SERVICE_COUNTS_TSV")" -eq 1
done

for service in influencer-dev-api influencer-dev-chat influencer-dev-voice
do
  desired="$(awk -F '\t' -v service="$service" '$1 == service { print $2 }' \
    "$SERVICE_COUNTS_TSV")"
  if [ "$desired" -eq 0 ]; then
    echo "$service began at desired count 0; stop and request a smoke-test decision"
    exit 2
  fi
done
```

현재 API task definition에서 `POSTGRES_DB`의 이름만 확인하고 secret 값은 읽지 않는다. `metadata`가 공유 RDS instance의 DB이므로 RDS instance 자체를 삭제하지 않는다. API reset은 통합 image의 Alembic chain이 소유한 table을 내렸다 다시 올리는 방식으로 제한한다.
다섯 service의 사전 desired count는 값이 공개되어도 민감하지 않은 위 로컬 TSV에 저장하며,
Task가 끝날 때까지 덮어쓰거나 삭제하지 않는다. API, chat 또는 voice가 처음부터 0이었다면
smoke에 필요한 임의의 수량을 대입하지 않고 사용자에게 어떤 service를 일시 기동할지 결정받는다.

- [ ] **Step 2: 파괴적 실행 승인을 받는다.**

사용자에게 다음 변경을 한 묶음으로 제시한다.

```text
backend/.env/deployments 세 release commit의 merge·push
통합 API image publish와 dev manifest 반영
dev ECS API/chat/voice/worker desired count 0
API Alembic downgrade base 후 upgrade head
통합 seed load
의존 서비스와 API 재기동
핵심 smoke
```

승인 전에는 merge, push, publish, scale-to-zero와 DB command를 실행하지 않는다.

- [ ] **Step 3: 세 release commit을 merge·push하고 통합 image digest를 확정한다.**

각 저장소의 기존 보호 규칙과 CI를 사용한다. Backend CI의 전체 test와 image publish가 성공한 같은 revision을 `deployments/dev/api-svc.yaml`이 가리켜야 한다.

Expected: manifest source revision과 ECR digest가 CI가 검증한 backend commit과 일치한다.

- [ ] **Step 4: dev 서비스를 정지한다.**

```bash
aws ecs update-service --cluster influencer-dev --service influencer-dev-api --desired-count 0
aws ecs update-service --cluster influencer-dev --service influencer-dev-chat --desired-count 0
aws ecs update-service --cluster influencer-dev --service influencer-dev-voice --desired-count 0
aws ecs update-service --cluster influencer-dev --service influencer-dev-chat-assessment --desired-count 0
aws ecs update-service --cluster influencer-dev --service influencer-dev-chat-presentation --desired-count 0
```

각 service가 stable이고 running count 0인지 확인한다. Gateway와 frontend artifact는 DB를 쓰지 않으므로 삭제하지 않고, smoke 전 새 release로 재배포한다.

- [ ] **Step 5: API-owned schema를 reset하고 migration·seed를 실행한다.**

검증된 통합 task definition과 현재 API network config를 사용하여 다음 one-off command를 순서대로 실행한다.

```text
alembic downgrade base
alembic upgrade head
python -m scripts.seed load
```

RDS instance나 `metadata` database 자체는 삭제하지 않는다. `chat-svc`가 사용하는 별도 DSN과 voice/gateway 저장소에는 명령을 실행하지 않는다. Seed 뒤 character 7개, chapter 21개와 Alembic head `038_character_catalog`을 확인한다.

- [ ] **Step 6: 의존 서비스부터 다시 배포한다.**

```bash
SERVICE_COUNTS_TSV="${TMPDIR:-/tmp}/influencer-dev-pre-rebuild-counts.tsv"
scripts/deploy.sh dev voice-svc
restore_service_count() {
  service="$1"
  desired="$(awk -F '\t' -v service="$service" '$1 == service { print $2 }' \
    "$SERVICE_COUNTS_TSV")"
  test -n "$desired"
  aws ecs update-service --cluster influencer-dev \
    --service "$service" --desired-count "$desired"
  aws ecs wait services-stable --cluster influencer-dev --services "$service"
}
restore_service_count influencer-dev-voice
scripts/deploy.sh dev chat-svc
restore_service_count influencer-dev-chat
restore_service_count influencer-dev-chat-assessment
restore_service_count influencer-dev-chat-presentation
scripts/deploy.sh dev gateway
scripts/deploy.sh dev api-svc
restore_service_count influencer-dev-api
scripts/deploy.sh dev frontend
```

배포 스크립트가 desired count 0을 그대로 보존하므로 각 새 task definition을 먼저 등록한 뒤
TSV에 저장한 사전 desired count를 명시적으로 복원한다. Chat worker도 `deploy_chat`이 새
task definition을 등록한 뒤 assessment와 presentation의 사전 수량으로 다시 맞춘다.
Expected: 다섯 service가 모두 관측한 사전 수량으로 복원되고 각 command가 성공하며, API
deploy log 순서가 migration → seed → service update다.

- [ ] **Step 7: 핵심 smoke를 실행한다.**

다음 여섯 결과만 release gate로 사용한다.

```text
API, chat, voice와 gateway health가 성공한다.
guest 인증으로 Bearer token을 얻는다.
seed 원장의 character UID와 public chapter 응답의 chapter UID가 고정값과 같다.
opening SSE가 accepted에서 output_ready 또는 명시적 failed terminal까지 도달한다.
message SSE와 turn events replay가 동작한다.
기존 동기식 대화 또는 call start/end 한 경로가 동작한다.
```

실패하면 새 코드를 즉시 덧붙이지 않는다. 로그와 response를 수집하고 원인을 분류한 뒤 해당 Task의 테스트로 재현한다.

- [ ] **Step 8: 배포 상태와 최종 source를 기록한다.**

```bash
SERVICE_COUNTS_TSV="${TMPDIR:-/tmp}/influencer-dev-pre-rebuild-counts.tsv"
aws ecs describe-services --cluster influencer-dev \
  --services influencer-dev-api influencer-dev-chat influencer-dev-voice \
  influencer-dev-chat-assessment influencer-dev-chat-presentation \
  --query 'services[].[serviceName,desiredCount,runningCount]' --output text \
  | LC_ALL=C sort > "${SERVICE_COUNTS_TSV%.tsv}-final.tsv"

awk -F '\t' 'BEGIN { OFS="\t" } { print $1, $2, $2 }' "$SERVICE_COUNTS_TSV" \
  > "${SERVICE_COUNTS_TSV%.tsv}-expected-final.tsv"
cmp "${SERVICE_COUNTS_TSV%.tsv}-expected-final.tsv" \
  "${SERVICE_COUNTS_TSV%.tsv}-final.tsv"
```

비교가 성공해야 다섯 service의 final desired·running count가 모두 사전 desired count와 같다고
판정한다. 최종 보고에는 backend revision, image digest, Alembic head, seed count, 수량 비교와
smoke 결과 및 deferred hardening만 포함한다. Secret, token과 사용자 대화 본문은 포함하지
않는다. 보고를 마친 뒤 세 로컬 TSV를 삭제한다.

---

## Final Verification Matrix

| Requirement | Evidence |
|---|---|
| Survivor API 보존 | `tests/test_api_surface_contract.py`와 대표 route regression |
| Message/opening 통합 | Task 4 focused stream suite |
| UID/chapter 기능 | Task 5 migration, sync, admin/public API suite |
| 빈 DB 재현 | Task 6 PostgreSQL migration·double-seed test |
| 단일 release source | README, manifest source revision과 ECR digest |
| 최소 배포 연결 | env key-only 검사와 `tests/api_seed_order.sh` |
| 실제 dev 동작 | Task 8 health·auth·UID·opening·message·legacy smoke |

## Completion Criteria

- [ ] Backend 기본 순서 전체 test suite가 통과한다.
- [ ] Alembic head가 `038_character_catalog` 하나다.
- [ ] 빈 PostgreSQL에서 migration과 seed 두 번 적재가 성공한다.
- [ ] 세 저장소 변경이 review open finding 0이다.
- [ ] Dev cold rebuild와 핵심 smoke가 통과한다.
- [ ] Dev API source가 `backend-deprecated` 하나로 수렴한다.
- [ ] `api-server`는 비교 자료로만 남고 배포 source에서 제거된다.
