# 이어하기 없는 UID·스테이지 통합 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 영상통화 이어하기 변경은 완전히 제외하고, canonical UID 전환과 서버 권위 스테이지 해금을 현재 각 저장소의 `main` 위에 다시 쌓아 Docker 및 iOS 시뮬레이터에서 검증 가능한 통합 후보를 만든다.

**Architecture:** chat-svc가 canonical character/chapter UID와 콘텐츠의 정본을 제공하고, api-svc는 해당 UID를 저장·위임하면서 기존의 비재개 통화 수명주기를 유지한다. api-svc는 이어하기 직전 통합점에서 재구성하고, chat-svc와 iOS는 현재 기능 브랜치를 보존한 채 별도 clean worktree에서 최신 `main`을 통합한다. 저장소의 Git 머지 순서는 chat-svc → api-svc → iOS이며, 실제 UID 운영 전환은 기존 콜드 전환 런북의 chat DB/code → content → api DB/code 순서를 별도 승인하에 따른다.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy async, Alembic, PostgreSQL 16/17, uv, pytest, Docker Compose, Swift, SwiftUI, XCTest, Xcode/iOS Simulator.

**Spec:** `docs/superpowers/specs/2026-08-31-clean-uid-stage-rollout-without-call-resume-design.md`

## Global Constraints

- 현재 api-svc 비교 브랜치 `codex/uid-api-rollout`과 worktree `/Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-api-rollout`을 수정·초기화·삭제하지 않는다. 이 계획 문서 커밋만 예외다.
- 이어하기 merge `568e7caa79237fbfb7f9682802ae0991ed7e926e`와 이어하기 head `9e0b8d97373f18a352e352b5dab82b6ed1e8d51b`를 새 api-svc 계보에 넣지 않는다.
- 사용자가 수정한 `/Users/johnhuh619/projects/deployments/local/compose.yaml`과 추적되지 않은 `/Users/johnhuh619/projects/deployments/local/product-local.sh`를 편집하거나 커밋하지 않는다.
- 사용자의 기존 Docker 볼륨을 삭제하지 않는다. 검증용 프로젝트 `dokilabs-clean`의 볼륨만 제거할 수 있다.
- 운영·스테이징 DB migration, 콘텐츠 promotion, 원격 배포와 원격 `main` 머지는 이 계획의 실행 범위가 아니다. 최종 증거를 제시한 뒤 각각 별도 승인을 받는다.
- 예상하지 않은 merge conflict, 기존 공유 DB에서 `043_resumable_video_call` 적용 흔적, UID alignment 실패가 나오면 그 단계에서 중단한다. 호환용 slug fallback이나 이어하기 shim을 만들지 않는다.
- 각 테스트 계층이 실패하면 원인을 확인하기 전에 다음 계층으로 넘어가지 않는다.
- 작업 중 파일 편집은 `apply_patch`로 수행하고, 관련 없는 dirty 파일은 보존한다.

---

### Task 1: 기준 커밋과 사용자 상태를 다시 고정한다

**Files:**

- Verify only: `/Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-api-rollout`
- Verify only: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-rollout`
- Verify only: `/Users/johnhuh619/projects/frontend/.worktrees/stage-unlock-ios`
- Verify only: `/Users/johnhuh619/projects/deployments`
- Verify only: `/Users/johnhuh619/projects/voice-service`
- Verify only: `/Users/johnhuh619/projects/streaming-gateway`

- [ ] **Step 1: api-svc 기준점과 문서 브랜치가 정확한지 확인한다.**

Run:

```bash
cd /Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-api-rollout
git cat-file -e 9e5371ef46b48f3017151e67b58f425d779e49a9^{commit}
git cat-file -e f32ce106357b9dc14bfd495327f4ae1fe3a0a053^{commit}
git cat-file -e 568e7caa79237fbfb7f9682802ae0991ed7e926e^{commit}
git cat-file -e 9e0b8d97373f18a352e352b5dab82b6ed1e8d51b^{commit}
test -z "$(git status --porcelain=v1 --untracked-files=all)"
```

Expected: 모두 exit 0. 이 계획 문서를 커밋한 뒤 그 full SHA를 `SOURCE_DOCS_SHA`로 기록한다.

- [ ] **Step 2: chat-svc와 iOS 후보 기준점을 확인한다.**

Run:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-rollout
test "$(git rev-parse HEAD)" = "408e71a17c0e87fc6db2e5fae4c7816cb24d49e0"
test "$(git rev-parse origin/main)" = "a30b4fe83841ac080bf27e301519afea2790e1aa"
test -z "$(git status --porcelain=v1 --untracked-files=all)"

cd /Users/johnhuh619/projects/frontend/.worktrees/stage-unlock-ios
test "$(git rev-parse HEAD)" = "797908dabce323baf18cb4640690e88c57dfba7d"
test "$(git rev-parse origin/main)" = "2023f7705d955cf644594eb9041e2c5e476507f5"
test -z "$(git status --porcelain=v1 --untracked-files=all)"
```

Expected: 모두 exit 0. 원격 추적 SHA가 달라졌으면 새 `main`을 자동 채택하지 말고 merge-tree 분석부터 다시 한다.

- [ ] **Step 3: 서비스와 배포 저장소의 사용자 상태를 기록한다.**

Run:

```bash
git -C /Users/johnhuh619/projects/voice-service status --short --branch
git -C /Users/johnhuh619/projects/voice-service rev-parse HEAD
git -C /Users/johnhuh619/projects/streaming-gateway status --short --branch
git -C /Users/johnhuh619/projects/streaming-gateway rev-parse HEAD
git -C /Users/johnhuh619/projects/deployments status --short --branch
```

Expected:

```text
voice-service: ba8c40336e8b8ead5bc934f193de2bc4e8f8d9f5, clean
streaming-gateway: 2387e38a60ae9d01b0ca01e5447120ab0c3d7554, clean
deployments: local/compose.yaml modified, local/product-local.sh untracked
```

- [ ] **Step 4: 새 worktree 경로가 비어 있는지 확인한다.**

Run:

```bash
test ! -e /Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-stage-rollout-clean
test ! -e /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-rollout-clean
test ! -e /Users/johnhuh619/projects/frontend/.worktrees/stage-unlock-ios-clean
```

Expected: 세 경로가 없다. 이미 있으면 삭제·재사용하지 않고 상태부터 분석한다.

---

### Task 2: 이어하기 직전에서 api-svc clean 통합 브랜치를 만든다

**Files:**

- Create worktree: `/Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-stage-rollout-clean`
- Restore: `docs/superpowers/specs/2026-08-31-clean-uid-stage-rollout-without-call-resume-design.md`
- Restore: `docs/superpowers/plans/2026-08-31-clean-uid-stage-rollout-without-call-resume.md`

- [ ] **Step 1: 고정된 merge 결과가 아직 무충돌인지 확인한다.**

Run:

```bash
cd /Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-api-rollout
git merge-tree --write-tree \
  9e5371ef46b48f3017151e67b58f425d779e49a9 \
  f32ce106357b9dc14bfd495327f4ae1fe3a0a053
```

Expected: tree SHA 하나와 exit 0. conflict 정보가 나오면 중단한다.

- [ ] **Step 2: pre-resume 통합점에서 새 worktree를 만든다.**

Run:

```bash
git -C /Users/johnhuh619/projects/backend-deprecated worktree add \
  -b codex/uid-stage-rollout-clean \
  /Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-stage-rollout-clean \
  9e5371ef46b48f3017151e67b58f425d779e49a9
```

Expected: 새 브랜치 HEAD가 정확히 `9e5371ef46b48f3017151e67b58f425d779e49a9`.

- [ ] **Step 3: symbolic `origin/main`이 아니라 고정 SHA를 merge한다.**

Run:

```bash
cd /Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-stage-rollout-clean
git merge --no-ff \
  f32ce106357b9dc14bfd495327f4ae1fe3a0a053 \
  -m "merge: integrate current main without call resume"
test -z "$(git diff --name-only --diff-filter=U)"
```

Expected: merge commit 생성, conflict 0개.

- [ ] **Step 4: 승인 문서 두 개만 원본 브랜치에서 복원·커밋한다.**

Run:

```bash
git restore --source=codex/uid-api-rollout -- \
  docs/superpowers/specs/2026-08-31-clean-uid-stage-rollout-without-call-resume-design.md \
  docs/superpowers/plans/2026-08-31-clean-uid-stage-rollout-without-call-resume.md
test "$(git diff --name-only | wc -l | tr -d ' ')" = "2"
git add docs/superpowers/specs/2026-08-31-clean-uid-stage-rollout-without-call-resume-design.md \
  docs/superpowers/plans/2026-08-31-clean-uid-stage-rollout-without-call-resume.md
git commit -m "docs: carry clean uid stage rollout plan"
```

Expected: product code가 포함되지 않은 문서 전용 커밋.

---

### Task 3: Alembic 체인을 테스트로 먼저 고정하고 두 부모를 수정한다

**Files:**

- Create: `tests/migrations/test_clean_rollout_chain.py`
- Modify: `alembic/versions/041_moderation.py:7`
- Verify only: `alembic/versions/044_voice_set_repair.py:20`
- Modify: `alembic/versions/046_opening_audio.py:17`

- [ ] **Step 1: 원하는 최종 체인을 표현하는 실패 테스트를 추가한다.**

Create `tests/migrations/test_clean_rollout_chain.py`:

```python
from pathlib import Path
from runpy import run_path


ROOT = Path(__file__).parents[2]
VERSIONS = ROOT / "alembic/versions"


def _migration(filename: str) -> dict:
    return run_path(str(VERSIONS / filename))


def test_uid_runtime_precedes_moderation():
    moderation = _migration("041_moderation.py")
    assert moderation["revision"] == "041_moderation"
    assert moderation["down_revision"] == "040_character_uid_runtime"


def test_main_migrations_follow_member_profile_without_resume_revision():
    voice_repair = _migration("044_voice_set_repair.py")
    stage_intro = _migration("045_stage_intro.py")
    opening_audio = _migration("046_opening_audio.py")
    assert voice_repair["down_revision"] == "042_member_profile"
    assert stage_intro["down_revision"] == "044_voice_set_repair"
    assert opening_audio["down_revision"] == "045_stage_intro"
    assert not (VERSIONS / "043_resumable_video_call.py").exists()
```

- [ ] **Step 2: 테스트가 의도한 두 곳에서 실패하는지 확인한다.**

Run:

```bash
uv run pytest -q tests/migrations/test_clean_rollout_chain.py
```

Expected: `041_moderation`의 실제 부모 `039_voice_set`, `046_opening_audio`의 실제 부모 `043_notice_config` 때문에 2개 assertion이 실패한다.

- [ ] **Step 3: migration 본문은 건드리지 않고 부모 두 줄만 수정한다.**

```python
# alembic/versions/041_moderation.py
down_revision = "040_character_uid_runtime"

# alembic/versions/046_opening_audio.py
down_revision = "045_stage_intro"
```

`044_voice_set_repair.down_revision = "042_member_profile"`은 유지한다.

- [ ] **Step 4: 체인 테스트와 Alembic head를 확인한다.**

Run:

```bash
uv run pytest -q tests/migrations/test_clean_rollout_chain.py
uv run alembic heads
```

Expected: `2 passed`, `046_opening_audio (head)`.

- [ ] **Step 5: 변경 범위를 확인하고 커밋한다.**

Run:

```bash
git diff --check
git add alembic/versions/041_moderation.py \
  alembic/versions/046_opening_audio.py \
  tests/migrations/test_clean_rollout_chain.py
git commit -m "fix(migrations): linearize uid stage rollout"
```

Expected: migration 부모 2줄과 새 테스트만 커밋된다.

---

### Task 4: 이어하기 부재를 자동 회귀 계약으로 고정한다

**Files:**

- Create: `tests/test_non_resumable_call_contract.py`
- Verify only: `app/api/schemas/conversation.py`
- Verify only: `app/api/schemas/chat_stream.py`
- Verify only: `app/models/video/video_chatting.py`
- Verify only: `app/models/chatting/chat_stream_turn.py`

- [ ] **Step 1: 공개 API·ORM·전용 파일 부재 테스트를 추가한다.**

Create `tests/test_non_resumable_call_contract.py`:

```python
from pathlib import Path

from app.api.schemas import conversation as conversation_schemas
from app.api.schemas.chat_stream import ChatStreamRequest, OpeningStreamRequest
from app.api.schemas.conversation import CallResponse, ConversationRow
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.video.video_chatting import VideoChatting


ROOT = Path(__file__).parents[1]


def test_public_call_contract_has_no_resume_projection():
    assert not hasattr(conversation_schemas, "CallStartResponse")
    assert "resumed" not in CallResponse.model_fields
    assert "session" not in CallResponse.model_fields
    assert "active_call" not in ConversationRow.model_fields
    assert "call_id" not in ChatStreamRequest.model_fields
    assert "call_id" not in OpeningStreamRequest.model_fields


def test_persistence_has_no_resume_binding_or_snapshot():
    for column in (
        "chat_svc_run_id",
        "settlement_stage",
        "result_video_url",
        "final_dialogue",
        "reason_codes",
    ):
        assert column not in VideoChatting.__table__.c
    assert "video_chatting_id" not in ChatStreamTurn.__table__.c


def test_resume_only_backend_files_are_absent():
    assert not (ROOT / "alembic/versions/043_resumable_video_call.py").exists()
    assert not (ROOT / "app/services/conversation/call_runtime.py").exists()
```

- [ ] **Step 2: 재구성된 트리가 계약을 만족하는지 확인한다.**

Run:

```bash
uv run pytest -q tests/test_non_resumable_call_contract.py
```

Expected: `3 passed`. 실패하면 파일을 개별 원복하지 말고 Task 2의 기준점/계보를 확인한다.

- [ ] **Step 3: 기존 비재개 수명주기 회귀 테스트를 함께 실행한다.**

Run:

```bash
uv run pytest -q \
  tests/services/test_guest_limits.py::test_reentering_after_talking_starts_a_new_call \
  tests/services/test_guest_limits.py::test_duplicate_request_before_talking_reuses_the_call \
  tests/routes/test_conversations_api.py::test_double_start_reuses_active_call \
  tests/routes/test_conversations_api.py::test_retry_after_end_creates_new_call_for_next_stage
```

Expected: `4 passed`.

- [ ] **Step 4: 회귀 계약만 커밋한다.**

Run:

```bash
git add tests/test_non_resumable_call_contract.py
git commit -m "test: lock non-resumable call contract"
```

Expected: product code 변경 없이 테스트 1개만 커밋된다.

---

### Task 5: chat-svc UID 후보에 현재 main을 별도 브랜치로 통합한다

**Files:**

- Create worktree: `/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-rollout-clean`
- Verify: chat-svc serving and full test gates

- [ ] **Step 1: 고정된 chat-svc merge가 무충돌인지 확인한다.**

Run:

```bash
cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-rollout
git merge-tree --write-tree \
  408e71a17c0e87fc6db2e5fae4c7816cb24d49e0 \
  a30b4fe83841ac080bf27e301519afea2790e1aa
```

Expected: tree SHA 하나와 exit 0.

- [ ] **Step 2: 기존 UID 브랜치를 보존한 clean worktree를 만든다.**

Run:

```bash
git -C /Users/johnhuh619/projects/relationship-quest-chat worktree add \
  -b codex/uid-canonical-rollout-clean \
  /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-rollout-clean \
  408e71a17c0e87fc6db2e5fae4c7816cb24d49e0
cd /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-rollout-clean
git merge --no-ff a30b4fe83841ac080bf27e301519afea2790e1aa \
  -m "merge: refresh canonical uid rollout on current main"
test -z "$(git diff --name-only --diff-filter=U)"
```

Expected: 충돌 없는 merge commit.

- [ ] **Step 3: serving gate와 전체 gate를 실행한다.**

Run:

```bash
uv sync --frozen
scripts/gate_serving.sh
scripts/gate_all.sh
```

Expected: ruff, serving tests, evaluation lane 모두 exit 0. 환경 의존 평가가 있다면 스킵 이유와 개수를 기록한다.

- [ ] **Step 4: UID-only 경계와 migration head를 확인한다.**

Run:

```bash
uv run alembic heads
rg -n "characterUid|chapterUid" docs/runbooks/character-chapter-uid-cutover.md \
  docs/deployment/chat-svc-internal-api.md
! rg -n "uid_to_slug|UID.to.slug|slug_fallback" src tests scripts
test -z "$(git status --porcelain=v1 --untracked-files=all)"
```

Expected: Alembic head `0020_uid_runtime_identity`, 새 slug fallback 0건, worktree clean.

---

### Task 6: 두 서비스 UID 원장이 정확히 일치하는지 교차 검증한다

**Files:**

- Verify: chat-svc `data/pointers/content-pointers-v1.json`
- Verify: chat-svc `data/quests`
- Verify: api-svc `data/seed/content.json`

- [ ] **Step 1: 두 worktree의 clean SHA를 기록한다.**

Run:

```bash
export RQC_RELEASE_WORKTREE=/Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-rollout-clean
export BACKEND_UID_WORKTREE=/Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-stage-rollout-clean
export APPROVED_RQC_SHA="$(git -C "$RQC_RELEASE_WORKTREE" rev-parse HEAD)"
export APPROVED_BACKEND_SHA="$(git -C "$BACKEND_UID_WORKTREE" rev-parse HEAD)"
test -z "$(git -C "$RQC_RELEASE_WORKTREE" status --porcelain=v1 --untracked-files=all)"
test -z "$(git -C "$BACKEND_UID_WORKTREE" status --porcelain=v1 --untracked-files=all)"
```

Expected: 두 full SHA와 clean 상태.

- [ ] **Step 2: 정식 alignment verifier를 실행한다.**

Run:

```bash
cd "$RQC_RELEASE_WORKTREE"
uv run python scripts/verify_platform_uid_alignment.py \
  --pointer-manifest data/pointers/content-pointers-v1.json \
  --quest-dir data/quests \
  --platform-seed "$BACKEND_UID_WORKTREE/data/seed/content.json"
```

Expected: exit 0, `aligned characters: 5`, `aligned chapters: 15`.

---

### Task 7: api-svc UID·통화·스테이지 회귀를 계층별로 검증한다

**Files:**

- Verify: `tests/migrations/test_uid_runtime_migration.py`
- Verify: `tests/test_character_chapter_api.py`
- Verify: `tests/test_character_chapter_model.py`
- Verify: `tests/test_character_chapter_sync.py`
- Verify: `tests/test_character_ledger.py`
- Verify: `tests/test_chat_stream_ledger.py`
- Verify: `tests/test_chat_svc.py`
- Verify: `tests/routes/test_character_profile.py`
- Verify: `tests/routes/test_conversations_api.py`

- [ ] **Step 1: UID migration과 원장 계층을 실행한다.**

Run:

```bash
cd /Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-stage-rollout-clean
uv sync --frozen
uv run pytest -q \
  tests/migrations/test_uid_runtime_migration.py \
  tests/test_character_chapter_api.py \
  tests/test_character_chapter_model.py \
  tests/test_character_chapter_sync.py \
  tests/test_character_ledger.py
```

Expected: 모두 통과. PostgreSQL URL이 없어 migration 테스트가 스킵되면 Task 8에서 반드시 실행한다.

- [ ] **Step 2: UID 위임·stream ledger·settlement 계층을 실행한다.**

Run:

```bash
uv run pytest -q tests/test_chat_stream_ledger.py tests/test_chat_svc.py
```

Expected: UID 요청, readiness, settlement 관련 테스트 모두 통과.

- [ ] **Step 3: 통화 수명주기와 stage unlock 계층을 실행한다.**

Run:

```bash
uv run pytest -q \
  tests/services/test_guest_limits.py \
  tests/routes/test_conversations_api.py \
  tests/routes/test_character_profile.py
```

Expected: 재진입 후 새 call, 말하기 전 중복 start 재사용, 성공 종료 후 stage 증가와 다음 stage unlock이 모두 통과.

- [ ] **Step 4: api-svc 전체 스위트와 저장소 문서 검증을 실행한다.**

Run:

```bash
uv run pytest
python scripts/sync-agent-skills --check
git diff --check
```

Expected: 테스트 실패 0, agent skill drift 0.

- [ ] **Step 5: LLMWiki 검사는 고정된 main 기준선과 비교한다.**

Run:

```bash
set +e
python scripts/llmwiki validate > /tmp/uid-stage-llmwiki-candidate.log 2>&1
CANDIDATE_LLMWIKI_STATUS=$?
set -e
git -C /Users/johnhuh619/projects/backend-deprecated worktree add --detach \
  /tmp/dokilabs-api-main-validation \
  f32ce106357b9dc14bfd495327f4ae1fe3a0a053
set +e
(
  cd /tmp/dokilabs-api-main-validation
  python scripts/llmwiki validate
) > /tmp/uid-stage-llmwiki-main.log 2>&1
MAIN_LLMWIKI_STATUS=$?
set -e
git -C /Users/johnhuh619/projects/backend-deprecated worktree remove \
  /tmp/dokilabs-api-main-validation
test "$CANDIDATE_LLMWIKI_STATUS" = "$MAIN_LLMWIKI_STATUS"
diff \
  <(rg '^ERROR:' /tmp/uid-stage-llmwiki-candidate.log || true) \
  <(rg '^ERROR:' /tmp/uid-stage-llmwiki-main.log || true)
```

Expected: 후보가 0이면 main도 0. 현재 기준선처럼 둘 다 `llmwiki/raw/2026-07-15-chat-v1-1-bubble-split-task-1.md`의 누락된 `../../.superpowers/sdd/task-1-brief.md`로 같은 오류를 내면 inherited finding으로 기록한다. 후보에만 새 ERROR가 있거나 exit status가 다르면 중단한다. mtime에 따라 달라지는 `source path is newer` warning은 ERROR 비교에서 제외한다. 이어하기 제거와 무관한 광범위 문서 수정을 이 브랜치에 섞지 않는다.

---

### Task 8: 독립 PostgreSQL에서 처음부터 migration head까지 검증한다

**Files:**

- Verify: `alembic/versions/*.py`
- Verify: `tests/migrations/*`
- Temporary runtime: Docker container `dokilabs-clean-migration-db`

- [ ] **Step 1: PostgreSQL 16 임시 컨테이너를 시작한다.**

Run:

```bash
test -z "$(docker ps -aq --filter name=^dokilabs-clean-migration-db$)"
docker run --rm -d \
  --name dokilabs-clean-migration-db \
  -e POSTGRES_USER=postgres \
  -e POSTGRES_PASSWORD=clean-rollout-password \
  -e POSTGRES_DB=postgres \
  -p 55432:5432 \
  postgres:16-alpine
until docker exec dokilabs-clean-migration-db pg_isready -U postgres -d postgres; do sleep 1; done
```

Expected: 임시 PostgreSQL이 55432에서 ready.

- [ ] **Step 2: 전체 migration 테스트를 실제 PostgreSQL에서 실행한다.**

Run:

```bash
cd /Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-stage-rollout-clean
MIGRATION_TEST_DATABASE_URL=postgresql://postgres:clean-rollout-password@127.0.0.1:55432/postgres \
  uv run pytest -q tests/migrations
```

Expected: migration test 전체 통과, 스킵 0.

- [ ] **Step 3: 빈 DB에 `head`를 적용한다.**

Run:

```bash
docker exec dokilabs-clean-migration-db createdb -U postgres clean_rollout
POSTGRES_HOST=127.0.0.1 \
POSTGRES_PORT=55432 \
POSTGRES_USER=postgres \
POSTGRES_PASSWORD=clean-rollout-password \
POSTGRES_DB=clean_rollout \
  uv run alembic upgrade head
docker exec dokilabs-clean-migration-db \
  psql -U postgres -d clean_rollout -Atc "SELECT version_num FROM alembic_version"
```

Expected: `046_opening_audio` 한 줄.

- [ ] **Step 4: 이어하기 DB 항목은 없고 UID·stage 항목은 있는지 검사한다.**

Run:

```bash
docker exec dokilabs-clean-migration-db psql -U postgres -d clean_rollout -Atc \
  "SELECT count(*) FROM information_schema.columns
   WHERE (table_name='video_chatting' AND column_name IN
     ('chat_svc_run_id','settlement_stage','result_video_url','final_dialogue','reason_codes'))
      OR (table_name='chat_stream_turn' AND column_name='video_chatting_id')"
docker exec dokilabs-clean-migration-db psql -U postgres -d clean_rollout -Atc \
  "SELECT table_name || '.' || column_name
   FROM information_schema.columns
   WHERE (table_name='character' AND column_name='character_uid')
      OR (table_name='character_chapter' AND column_name IN ('chapter_uid','chapter_slug'))
      OR (table_name='member_character' AND column_name='stage')
   ORDER BY 1"
```

Expected: 첫 쿼리 `0`; 두 번째 쿼리는 `character.character_uid`, `character_chapter.chapter_slug`, `character_chapter.chapter_uid`, `member_character.stage`.

- [ ] **Step 5: 임시 PostgreSQL을 정리한다.**

Run:

```bash
docker rm -f dokilabs-clean-migration-db
```

Expected: 사용자 볼륨과 무관한 임시 컨테이너만 제거된다.

---

### Task 9: api-svc 계보·source·diff에서 이어하기 잔존을 판정한다

**Files:**

- Verify: api-svc git history and final tree
- Compare: `codex/uid-api-rollout`

- [ ] **Step 1: 포함·제외 커밋을 ancestry로 확인한다.**

Run:

```bash
cd /Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-stage-rollout-clean
git merge-base --is-ancestor 9e5371ef46b48f3017151e67b58f425d779e49a9 HEAD
git merge-base --is-ancestor f32ce106357b9dc14bfd495327f4ae1fe3a0a053 HEAD
! git merge-base --is-ancestor 568e7caa79237fbfb7f9682802ae0991ed7e926e HEAD
! git merge-base --is-ancestor 9e0b8d97373f18a352e352b5dab82b6ed1e8d51b HEAD
```

Expected: 네 명령 모두 exit 0.

- [ ] **Step 2: 이어하기 파일과 정확한 심볼이 없는지 확인한다.**

Run:

```bash
test ! -e alembic/versions/043_resumable_video_call.py
test ! -e app/services/conversation/call_runtime.py
! rg -n \
  "CallStartResponse|active_call|resumed|resume_snapshot|callId.*ChatStreamRequest" \
  app alembic docs/schema.sql docs/erd.html
```

Expected: 파일 부재, match 0. 승인 설계/계획 문서는 이어하기를 설명하므로 검색 범위에서 제외한다.

- [ ] **Step 3: main 대비 변경과 이어하기 포함 브랜치 대비 차이를 검토한다.**

Run:

```bash
git diff --stat f32ce106357b9dc14bfd495327f4ae1fe3a0a053...HEAD
git diff --name-status f32ce106357b9dc14bfd495327f4ae1fe3a0a053...HEAD
git diff --name-status HEAD..codex/uid-api-rollout
git log --graph --decorate --oneline --max-count=40
```

Expected: main 대비 UID·stage·migration 부모·회귀 테스트·문서만 설명 가능하다. 이어하기 포함 브랜치와의 주된 차이는 resume API/runtime/migration/snapshot/tests다. 설명되지 않는 파일이 있으면 Docker 단계로 넘어가지 않는다.

---

### Task 10: 사용자 compose를 수정하지 않고 격리된 Docker 통합 환경을 띄운다

**Files:**

- Verify only: `/Users/johnhuh619/projects/deployments/local/compose.yaml`
- Create temporary: `/tmp/dokilabs-clean-rollout.compose.yaml`
- Build context: api-svc clean worktree
- Build context: chat-svc clean worktree

- [ ] **Step 1: 사용자 compose 상태와 필수 env 파일을 재확인한다.**

Run:

```bash
git -C /Users/johnhuh619/projects/deployments status --short
test -f /Users/johnhuh619/projects/deployments/local/compose.yaml
test -f /Users/johnhuh619/projects/.env/local/api-svc/.env
```

Expected: 사용자 dirty 파일은 그대로이며 api env 파일이 존재한다. secret 내용은 출력하지 않는다.

- [ ] **Step 2: `apply_patch`로 임시 build-context override를 만든다.**

Create `/tmp/dokilabs-clean-rollout.compose.yaml`:

```yaml
services:
  api-migrate:
    build:
      context: /Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-stage-rollout-clean
  chat-migrate:
    build:
      context: /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-rollout-clean
```

Expected: 상속된 Dockerfile 경로는 Compose mapping merge로 유지된다.

- [ ] **Step 3: alternate compose가 clean worktree를 해석하는지 확인한다.**

Run:

```bash
cd /Users/johnhuh619/projects/deployments/local
COMPOSE=(docker compose \
  --file /Users/johnhuh619/projects/deployments/local/compose.yaml \
  --file /tmp/dokilabs-clean-rollout.compose.yaml \
  --project-directory /Users/johnhuh619/projects/deployments/local \
  --project-name dokilabs-clean)
"${COMPOSE[@]}" config --quiet
"${COMPOSE[@]}" config --format json | python3 -c '
import json, sys
config = json.load(sys.stdin)
assert config["services"]["api-migrate"]["build"]["context"].endswith("uid-stage-rollout-clean")
assert config["services"]["chat-migrate"]["build"]["context"].endswith("uid-canonical-rollout-clean")
'
```

Expected: config exit 0, 두 assertion 통과.

- [ ] **Step 4: 기존 로컬 프로젝트는 볼륨을 보존한 채 내리고 clean 프로젝트만 초기화한다.**

Run:

```bash
docker compose \
  --file /Users/johnhuh619/projects/deployments/local/compose.yaml \
  --project-directory /Users/johnhuh619/projects/deployments/local \
  --project-name dokilabs-local \
  down --remove-orphans
"${COMPOSE[@]}" down --volumes --remove-orphans
```

Expected: `dokilabs-local` 볼륨은 남고 이전 `dokilabs-clean` 볼륨만 제거된다.

- [ ] **Step 5: clean stack을 build하고 health까지 기다린다.**

Run:

```bash
"${COMPOSE[@]}" up --detach --build --wait --wait-timeout 900
"${COMPOSE[@]}" ps
curl --fail-with-body --silent http://127.0.0.1:8000/health
curl --fail-with-body --silent http://127.0.0.1:8010/ready
```

Expected: 필수 서비스 healthy, migrate/seed/content job exit 0.

- [ ] **Step 6: 두 DB head와 UID 카탈로그 경계를 확인한다.**

Run:

```bash
"${COMPOSE[@]}" exec -T api-db \
  psql -U postgres -d dokilabs -Atc "SELECT version_num FROM alembic_version"
"${COMPOSE[@]}" exec -T chat-db \
  psql -U rqc -d rqc -Atc "SELECT version_num FROM alembic_version"
CHARACTER_ID="$("${COMPOSE[@]}" exec -T api-db psql -U postgres -d dokilabs -Atc \
  "SELECT id FROM character WHERE handle='lee-seoyeon'")"
CHARACTER_UID="$("${COMPOSE[@]}" exec -T api-db psql -U postgres -d dokilabs -Atc \
  "SELECT character_uid FROM character WHERE id=$CHARACTER_ID")"
curl --fail-with-body --silent \
  -H "X-User-Id: 900001" \
  -H "X-RQC-Internal-Token: local-chat-token" \
  "http://127.0.0.1:8010/v1/characters/$CHARACTER_UID" | python3 -m json.tool
```

Expected: API `046_opening_audio`, chat `0020_uid_runtime_identity`, UUID 경로 2xx와 세 chapter UID.

- [ ] **Step 7: 말하기 전 중복 start는 같은 call인지 검증한다.**

Run:

```bash
AUTH_JSON="$(curl --fail-with-body --silent -X POST \
  -H 'Content-Type: application/json' -d '{}' \
  http://127.0.0.1:8000/api/v1/auth/guest)"
ACCESS_TOKEN="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])' <<<"$AUTH_JSON")"
MEMBER_ID="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["member"]["id"])' <<<"$AUTH_JSON")"
FIRST_JSON="$(curl --fail-with-body --silent -X POST \
  -H "Authorization: Bearer $ACCESS_TOKEN" \
  "http://127.0.0.1:8000/api/v1/conversations/$CHARACTER_ID/calls")"
FIRST_CALL_ID="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["call_id"])' <<<"$FIRST_JSON")"
DUPLICATE_CALL_ID="$(curl --fail-with-body --silent -X POST \
  -H "Authorization: Bearer $ACCESS_TOKEN" \
  "http://127.0.0.1:8000/api/v1/conversations/$CHARACTER_ID/calls" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["call_id"])')"
test "$DUPLICATE_CALL_ID" = "$FIRST_CALL_ID"
python3 -c 'import json,sys; b=json.load(sys.stdin); assert "resumed" not in b; assert "session" not in b' \
  <<<"$FIRST_JSON"
```

Expected: 두 call ID가 같고 resume 필드는 없다.

- [ ] **Step 8: 한마디 후 재진입은 이전 call을 종료하고 새 call을 만드는지 검증한다.**

Run:

```bash
"${COMPOSE[@]}" exec -T api-db psql -U postgres -d dokilabs -v ON_ERROR_STOP=1 -c \
  "INSERT INTO chatting_history
     (chatting_room_id, video_chatting_id, sender_type, message_type, content, created_at)
   SELECT id, $FIRST_CALL_ID, 'user', 'text', '도커 재진입 검증', now()
   FROM chatting_room
   WHERE member_id=$MEMBER_ID AND character_id=$CHARACTER_ID
   ORDER BY id DESC LIMIT 1"
SECOND_CALL_ID="$(curl --fail-with-body --silent -X POST \
  -H "Authorization: Bearer $ACCESS_TOKEN" \
  "http://127.0.0.1:8000/api/v1/conversations/$CHARACTER_ID/calls" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["call_id"])')"
test "$SECOND_CALL_ID" != "$FIRST_CALL_ID"
THIRD_CALL_ID="$(curl --fail-with-body --silent -X POST \
  -H "Authorization: Bearer $ACCESS_TOKEN" \
  "http://127.0.0.1:8000/api/v1/conversations/$CHARACTER_ID/calls" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["call_id"])')"
test "$THIRD_CALL_ID" = "$SECOND_CALL_ID"
"${COMPOSE[@]}" exec -T api-db psql -U postgres -d dokilabs -Atc \
  "SELECT id || ':' || status FROM video_chatting
   WHERE id IN ($FIRST_CALL_ID,$SECOND_CALL_ID) ORDER BY id"
```

Expected: first와 second는 다르고 second와 third는 같다. DB 상태는 first `ended`, second `active`.

- [ ] **Step 9: 외부 LLM 정산 없이 stage 1 성공과 stage 2 unlock을 검증한다.**

Run:

```bash
STAGE_AUTH_JSON="$(curl --fail-with-body --silent -X POST \
  -H 'Content-Type: application/json' -d '{}' \
  http://127.0.0.1:8000/api/v1/auth/guest)"
STAGE_TOKEN="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])' <<<"$STAGE_AUTH_JSON")"
STAGE_CALL_ID="$(curl --fail-with-body --silent -X POST \
  -H "Authorization: Bearer $STAGE_TOKEN" \
  "http://127.0.0.1:8000/api/v1/conversations/$CHARACTER_ID/calls" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["call_id"])')"
restore_stage_sync() {
  "${COMPOSE[@]}" exec -T api-db psql -U postgres -d dokilabs -c \
    "UPDATE character_chapter SET synced_at=now()
     WHERE character_id=$CHARACTER_ID AND number=1"
}
trap restore_stage_sync EXIT
"${COMPOSE[@]}" exec -T api-db psql -U postgres -d dokilabs -c \
  "UPDATE character_chapter SET synced_at=NULL
   WHERE character_id=$CHARACTER_ID AND number=1"
STAGE_END_JSON="$(curl --fail-with-body --silent -X POST \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $STAGE_TOKEN" \
  -d '{"mission_cleared":true}' \
  "http://127.0.0.1:8000/api/v1/calls/$STAGE_CALL_ID/end")"
python3 -c 'import json,sys; b=json.load(sys.stdin); assert b["mission_stage"]==1; assert b["mission_cleared"] is True; assert b["stage"]==1' \
  <<<"$STAGE_END_JSON"
PROFILE_JSON="$(curl --fail-with-body --silent \
  -H "Authorization: Bearer $STAGE_TOKEN" \
  "http://127.0.0.1:8000/api/v1/characters/$CHARACTER_ID")"
python3 -c 'import json,sys; b=json.load(sys.stdin); assert b["stage"]==1; assert b["available_stages"]==[1,2]' \
  <<<"$PROFILE_JSON"
restore_stage_sync
trap - EXIT
```

Expected: 종료 응답과 프로필 모두 stage 1, stages 1·2 unlocked.

- [ ] **Step 10: 실제 DB의 resume 컬럼 0개와 로그를 보존한다.**

Run:

```bash
"${COMPOSE[@]}" exec -T api-db psql -U postgres -d dokilabs -Atc \
  "SELECT count(*) FROM information_schema.columns
   WHERE (table_name='video_chatting' AND column_name IN
      ('chat_svc_run_id','settlement_stage','result_video_url','final_dialogue','reason_codes'))
      OR (table_name='chat_stream_turn' AND column_name='video_chatting_id')"
"${COMPOSE[@]}" logs --no-color --since 30m > /tmp/dokilabs-clean-compose.log
```

Expected: count `0`. 현재 compose에 8099 audio bridge가 없어 생기는 음성 오류는 통화 수명주기와 별도 finding으로 기록한다.

---

### Task 11: 기존 iOS stage 브랜치가 clean backend와 맞는지 baseline을 잡는다

**Files:**

- Verify: `/Users/johnhuh619/projects/frontend/.worktrees/stage-unlock-ios/IOS/dokilabs.xcodeproj`
- Verify: `IOS/dokilabsTests/CallStageTests.swift`
- Temporary: `/tmp/dokilabs-stage-baseline-derived`

- [ ] **Step 1: 이 Task부터 `build-ios-apps:ios-debugger-agent` skill을 불러 simulator 명령과 UI 관찰을 수행한다.**

Expected: skill 지침을 읽은 뒤 현재 booted simulator를 사용한다.

- [ ] **Step 2: 고정된 stage 브랜치에서 전체 XCTest baseline을 실행한다.**

Run:

```bash
cd /Users/johnhuh619/projects/frontend/.worktrees/stage-unlock-ios
xcodebuild \
  -project IOS/dokilabs.xcodeproj \
  -scheme dokilabs \
  -destination 'platform=iOS Simulator,id=F63107A0-0B7C-4015-A984-3576DED74914' \
  -derivedDataPath /tmp/dokilabs-stage-baseline-derived \
  test
```

Expected: `** TEST SUCCEEDED **`; `CallStageTests` 15개 통과. 실패하면 iOS main merge를 시작하지 않는다.

---

### Task 12: iOS stage 브랜치에 현재 main을 양쪽 기능을 보존해 통합한다

**Files:**

- Create worktree: `/Users/johnhuh619/projects/frontend/.worktrees/stage-unlock-ios-clean`
- Merge conflict: `IOS/dokilabs/Models/CallMission.swift`
- Merge conflict: `IOS/dokilabs/Views/VideoCallView.swift`
- Verify: `IOS/dokilabsTests/CallStageTests.swift`

- [ ] **Step 1: 예상한 두 파일에서만 충돌하는지 사전 확인한다.**

Run:

```bash
cd /Users/johnhuh619/projects/frontend/.worktrees/stage-unlock-ios
git merge-tree --write-tree \
  797908dabce323baf18cb4640690e88c57dfba7d \
  2023f7705d955cf644594eb9041e2c5e476507f5
```

Expected: conflict 경로가 정확히 `CallMission.swift`, `VideoCallView.swift` 두 개. 다른 conflict가 나오면 중단한다.

- [ ] **Step 2: 원본 브랜치를 보존한 새 worktree에서 merge를 시작한다.**

Run:

```bash
git -C /Users/johnhuh619/projects/frontend worktree add \
  -b codex/stage-unlock-ios-clean \
  /Users/johnhuh619/projects/frontend/.worktrees/stage-unlock-ios-clean \
  797908dabce323baf18cb4640690e88c57dfba7d
cd /Users/johnhuh619/projects/frontend/.worktrees/stage-unlock-ios-clean
git merge --no-ff 2023f7705d955cf644594eb9041e2c5e476507f5 || true
git diff --name-only --diff-filter=U
```

Expected: unresolved 경로 2개만 출력된다.

- [ ] **Step 3: `CallMission.swift` additive conflict를 해결한다.**

Preserve all:

- stage branch의 `CallMission.stageIndex(activeStage:completedRelationshipStage:)`
- main의 `guestTurnLimit`
- main의 `GuestCallGate`

Do not select either parent wholesale. Verify:

```bash
! rg -n '^(<<<<<<<|=======|>>>>>>>)' IOS/dokilabs/Models/CallMission.swift
rg -n 'stageIndex|guestTurnLimit|GuestCallGate' IOS/dokilabs/Models/CallMission.swift
```

Expected: marker 0개, 세 심볼 모두 존재.

- [ ] **Step 4: `VideoCallView.swift`에서 stage 권위와 최신 main UX를 모두 보존한다.**

Preserve stage branch:

- `nextStageAfterSuccess`, `nextStageRefreshGeneration`, `wardrobeCatalog`
- `refreshNextStage`
- active/server stage를 `CallMission.stageIndex`로 해석하는 경로

Preserve current main:

- 앱 전체 게스트 턴 제한과 가입 유도
- 간소화된 화면 문구
- girlfriend 단계 opening audio guard
- 통화 이탈 시 speech bridge stop 요청
- 결과 영상 음소거

Do not add resumed session projection, prior turn restoration, previous message snapshot, or `resumed`/`session` response consumption.

- [ ] **Step 5: conflict 해소 상태에서 stage 테스트와 전체 테스트를 실행한다.**

Run:

```bash
! rg -n '^(<<<<<<<|=======|>>>>>>>)' IOS/dokilabs/Views/VideoCallView.swift
git add IOS/dokilabs/Models/CallMission.swift IOS/dokilabs/Views/VideoCallView.swift
test -z "$(git diff --name-only --diff-filter=U)"
xcodebuild \
  -project IOS/dokilabs.xcodeproj \
  -scheme dokilabs \
  -destination 'platform=iOS Simulator,id=F63107A0-0B7C-4015-A984-3576DED74914' \
  -derivedDataPath /tmp/dokilabs-clean-derived \
  -only-testing:dokilabsTests/CallStageTests \
  test
xcodebuild \
  -project IOS/dokilabs.xcodeproj \
  -scheme dokilabs \
  -destination 'platform=iOS Simulator,id=F63107A0-0B7C-4015-A984-3576DED74914' \
  -derivedDataPath /tmp/dokilabs-clean-derived \
  test
```

Expected: 두 실행 모두 `** TEST SUCCEEDED **`.

- [ ] **Step 6: merge commit을 완료한다.**

Run:

```bash
git diff --check
git commit --no-edit
test -z "$(git status --porcelain=v1 --untracked-files=all)"
```

Expected: iOS main merge commit 생성, worktree clean.

---

### Task 13: clean iOS 앱으로 실제 재진입과 stage unlock을 검증한다

**Files:**

- App: `/tmp/dokilabs-clean-derived/Build/Products/Debug-iphonesimulator/dokilabs.app`
- Simulator: `F63107A0-0B7C-4015-A984-3576DED74914`
- Bundle ID: `com.dokilabs.dokilabs`
- Evidence: `/tmp/dokilabs-clean-ios-first-call.png`
- Evidence: `/tmp/dokilabs-clean-ios-reentered-call.png`
- Evidence: `/tmp/dokilabs-clean-ios-stage-unlocked.png`

- [ ] **Step 1: clean build를 새 설치로 시작한다.**

Run:

```bash
xcrun simctl uninstall F63107A0-0B7C-4015-A984-3576DED74914 \
  com.dokilabs.dokilabs || true
xcrun simctl install F63107A0-0B7C-4015-A984-3576DED74914 \
  /tmp/dokilabs-clean-derived/Build/Products/Debug-iphonesimulator/dokilabs.app
xcrun simctl launch F63107A0-0B7C-4015-A984-3576DED74914 \
  com.dokilabs.dokilabs
```

Expected: 앱 launch 성공, Debug API `127.0.0.1:8000`, gateway `127.0.0.1:8090`.

- [ ] **Step 2: 준비된 캐릭터 첫 통화를 열고 call ID를 기록한다.**

Use the iOS debugger skill to select `lee-seoyeon`, enter call, and capture:

```bash
cd /Users/johnhuh619/projects/deployments/local
COMPOSE=(docker compose \
  --file /Users/johnhuh619/projects/deployments/local/compose.yaml \
  --file /tmp/dokilabs-clean-rollout.compose.yaml \
  --project-directory /Users/johnhuh619/projects/deployments/local \
  --project-name dokilabs-clean)
CHARACTER_ID="$("${COMPOSE[@]}" exec -T api-db psql -U postgres -d dokilabs -Atc \
  "SELECT id FROM character WHERE handle='lee-seoyeon'")"
IOS_CALL_ROW="$("${COMPOSE[@]}" exec -T api-db psql -U postgres -d dokilabs -Atc \
  "SELECT member_id || ':' || id || ':' || status
   FROM video_chatting ORDER BY id DESC LIMIT 1")"
IFS=: read -r IOS_MEMBER_ID IOS_FIRST_CALL_ID IOS_FIRST_STATUS <<<"$IOS_CALL_ROW"
test "$IOS_FIRST_STATUS" = "active"
xcrun simctl io F63107A0-0B7C-4015-A984-3576DED74914 screenshot \
  /tmp/dokilabs-clean-ios-first-call.png
```

Expected: 최신 call `active`; `IOS_MEMBER_ID`와 `IOS_FIRST_CALL_ID`를 기록한다.

- [ ] **Step 3: 실제 UI에서 한 턴을 보내고 user history 저장을 확인한다.**

Run after sending text in the simulator:

```bash
"${COMPOSE[@]}" exec -T api-db psql -U postgres -d dokilabs -Atc \
  "SELECT count(*) FROM chatting_history
   WHERE video_chatting_id=$IOS_FIRST_CALL_ID AND sender_type='user'"
```

Expected: count 1 이상. provider/음성 장애로 전송 자체가 불가능하면 DB insert로 대체하지 않고 라이브 실패와 원인을 기록한다.

- [ ] **Step 4: end 호출 없이 나갔다 같은 캐릭터 통화로 다시 들어간다.**

Run:

```bash
IOS_SECOND_CALL_ID="$("${COMPOSE[@]}" exec -T api-db psql -U postgres -d dokilabs -Atc \
  "SELECT id FROM video_chatting
   WHERE member_id=$IOS_MEMBER_ID AND character_id=$CHARACTER_ID
   ORDER BY id DESC LIMIT 1")"
test "$IOS_SECOND_CALL_ID" != "$IOS_FIRST_CALL_ID"
IOS_CALL_STATES="$("${COMPOSE[@]}" exec -T api-db psql -U postgres -d dokilabs -Atc \
  "SELECT id || ':' || status FROM video_chatting
   WHERE member_id=$IOS_MEMBER_ID AND character_id=$CHARACTER_ID
   ORDER BY id DESC LIMIT 2")"
test "$(printf '%s\n' "$IOS_CALL_STATES" | sed -n '1p')" = "$IOS_SECOND_CALL_ID:active"
test "$(printf '%s\n' "$IOS_CALL_STATES" | sed -n '2p')" = "$IOS_FIRST_CALL_ID:ended"
xcrun simctl io F63107A0-0B7C-4015-A984-3576DED74914 screenshot \
  /tmp/dokilabs-clean-ios-reentered-call.png
```

Expected: 새 ID `active`, 첫 ID `ended`; UI turn/history는 초기 상태이며 이전 user bubble을 복원하지 않는다.

- [ ] **Step 5: simulator 회원의 stage를 결정적으로 해금한다.**

Run:

```bash
IOS_TOKEN="$("${COMPOSE[@]}" exec -T api python -c \
  "from app.services.auth import create_access_token; print(create_access_token($IOS_MEMBER_ID))" \
  | tr -d '\r')"
restore_ios_stage_sync() {
  "${COMPOSE[@]}" exec -T api-db psql -U postgres -d dokilabs -c \
    "UPDATE character_chapter SET synced_at=now()
     WHERE character_id=$CHARACTER_ID AND number=1"
}
trap restore_ios_stage_sync EXIT
"${COMPOSE[@]}" exec -T api-db psql -U postgres -d dokilabs -c \
  "UPDATE character_chapter SET synced_at=NULL
   WHERE character_id=$CHARACTER_ID AND number=1"
IOS_END_JSON="$(curl --fail-with-body --silent -X POST \
  -H 'Content-Type: application/json' \
  -H "Authorization: Bearer $IOS_TOKEN" \
  -d '{"mission_cleared":true}' \
  "http://127.0.0.1:8000/api/v1/calls/$IOS_SECOND_CALL_ID/end")"
python3 -c 'import json,sys; b=json.load(sys.stdin); assert b["mission_stage"]==1; assert b["mission_cleared"] is True; assert b["stage"]==1' \
  <<<"$IOS_END_JSON"
restore_ios_stage_sync
trap - EXIT
IOS_PROFILE_JSON="$(curl --fail-with-body --silent \
  -H "Authorization: Bearer $IOS_TOKEN" \
  "http://127.0.0.1:8000/api/v1/characters/$CHARACTER_ID")"
python3 -c 'import json,sys; b=json.load(sys.stdin); assert b["stage"]==1; assert b["available_stages"]==[1,2]' \
  <<<"$IOS_PROFILE_JSON"
```

Use the iOS debugger skill to leave the ended call, refresh the profile/stage picker, and verify stage 2 is playable.

Expected: API response stage 1; 앱 profile/stage picker에서 stage 2 playable.

- [ ] **Step 6: 앱 재실행 후 stage가 유지되는지 확인한다.**

Run:

```bash
xcrun simctl terminate F63107A0-0B7C-4015-A984-3576DED74914 \
  com.dokilabs.dokilabs
xcrun simctl launch F63107A0-0B7C-4015-A984-3576DED74914 \
  com.dokilabs.dokilabs
xcrun simctl io F63107A0-0B7C-4015-A984-3576DED74914 screenshot \
  /tmp/dokilabs-clean-ios-stage-unlocked.png
```

Expected: 재실행 후 stage 2가 열려 있고 API DB의 `member_character.stage`는 1.

- [ ] **Step 7: audio bridge 한계를 별도 판정한다.**

Expected: local compose에 port 8099 audio bridge가 없어 생기는 오류는 별도 finding이다. 텍스트 통화의 call lifecycle과 stage unlock 성공 증거를 음성 오류로 대체하지 않는다.

---

### Task 14: 최종 후보를 검증하고 main 머지 순서를 제시한다

**Files:**

- Verify: three clean worktrees
- Verify: `/tmp/dokilabs-clean-compose.log`
- Verify: three iOS screenshots

- [ ] **Step 1: 세 후보 SHA와 clean 상태를 기록한다.**

Run:

```bash
git -C /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-rollout-clean status --short --branch
git -C /Users/johnhuh619/projects/relationship-quest-chat/.worktrees/uid-canonical-rollout-clean rev-parse HEAD
git -C /Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-stage-rollout-clean status --short --branch
git -C /Users/johnhuh619/projects/backend-deprecated/.worktrees/uid-stage-rollout-clean rev-parse HEAD
git -C /Users/johnhuh619/projects/frontend/.worktrees/stage-unlock-ios-clean status --short --branch
git -C /Users/johnhuh619/projects/frontend/.worktrees/stage-unlock-ios-clean rev-parse HEAD
```

Expected: 세 worktree 모두 clean, full SHA 세 개 기록.

- [ ] **Step 2: 검증 증거를 한 표로 정리한다.**

Record exact pass/fail evidence for:

1. chat-svc serving/full gate
2. 5 characters / 15 chapters UID alignment
3. api-svc targeted/full pytest
4. PostgreSQL migration suite and head `046_opening_audio`
5. no-resume ancestry/API/model/DB checks
6. Docker health and deterministic call lifecycle
7. Docker stage unlock
8. iOS full XCTest
9. simulator new call after reentry
10. simulator stage unlock after relaunch
11. audio bridge separate finding

- [ ] **Step 3: 저장소 Git 통합 순서를 고정해 사용자에게 승인받는다.**

```text
1. relationship-quest-chat: codex/uid-canonical-rollout-clean
2. backend-deprecated:      codex/uid-stage-rollout-clean
3. frontend iOS:            codex/stage-unlock-ios-clean
```

chat-svc가 UID 정본을 먼저 고정하고, api-svc가 UID-only 계약과 비재개 call/stage 계약을 고정하며, iOS가 마지막으로 서버 계약을 소비한다. 실제 운영 UID 전환은 `docs/runbooks/character-chapter-uid-cutover.md`에 따라 traffic 중단 및 별도 승인 후 chat migration/code → Quest v4 content → api migration/code 순서로 수행한다.

- [ ] **Step 4: 원격 main을 변경하지 않고 통합 선택지만 제시한다.**

Present:

1. 세 브랜치를 위 순서로 PR 생성
2. 로컬 main에 위 순서로 merge하되 push하지 않음
3. 검증 브랜치만 보존하고 추가 수정

Do not merge, push, delete old branches/worktrees, or delete user Docker volumes without new explicit approval.

- [ ] **Step 5: clean stack 정리 여부를 확인한다.**

If cleanup is approved:

```bash
cd /Users/johnhuh619/projects/deployments/local
COMPOSE=(docker compose \
  --file /Users/johnhuh619/projects/deployments/local/compose.yaml \
  --file /tmp/dokilabs-clean-rollout.compose.yaml \
  --project-directory /Users/johnhuh619/projects/deployments/local \
  --project-name dokilabs-clean)
"${COMPOSE[@]}" down --volumes --remove-orphans
```

Expected: `dokilabs-clean` runtime만 제거된다. `dokilabs-local` 볼륨과 모든 git worktree는 보존한다.
