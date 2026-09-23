# Resumable Call Implementation Plan

> **For agentic workers:** superpowers:subagent-driven-development를 사용한다. 각 Task는 자기 테스트로 닫히는 독립 단위이고, Task 간 의존은 **Interfaces** 블록의 이름·타입으로만 전달된다. commit/push는 사용자가 명시 요청할 때만 한다. 운영 DB·외부 chat-svc 호출은 하지 않는다(테스트는 httpx MockTransport·monkeypatch·SQLite/disposable PG).

**Goal:** 이탈한 통화를 finalize·포기 전까지 같은 call_id·같은 run으로 재진입·조회·정산할 수 있게 한다.

**Architecture:** chat-svc는 손대지 않는다(run·전사가 이미 영속). api-svc `start_call`이 열린 통화의 run 생존 상태를 chat-svc 스냅샷 한 번으로 판정해 살아 있으면 그대로 돌려주고, 새 조회 API(`GET /calls/{id}`)가 chat-svc run 전사를 그대로 투영한다. 이탈은 `/leave`(상태 불변 마커), 포기는 기존 `/abandon`이다. DB 마이그레이션 없음.

**Tech Stack:** FastAPI, Pydantic v2, SQLAlchemy async, httpx MockTransport, pytest-asyncio. 테스트 실행은 `uv run pytest -q <path>`.

**Spec:** `docs/superpowers/specs/2026-09-22-resumable-call-design.md`

## Global Constraints

- `video_chatting`·`chat_stream_turn`에 컬럼을 추가하지 않는다. `app/services/conversation/call_runtime.py`를 만들지 않는다.
- 전사의 정본은 chat-svc `GET /v1/runs/{runId}`의 `messages`다. api-svc에 복사본 테이블을 만들지 않는다.
- `mission_stage`·게스트 통화 횟수·`/end`·durable finalization·`/abandon`의 동작은 바꾸지 않는다.
- lock 순서는 기존대로 pair advisory lock → call → intent → run이다(`finalization.py` 모듈 docstring).
- chat-svc 조회 실패(`None`)는 "모른다"이며 새 통화를 열 근거가 아니다 — 낙관적으로 이어한다.
- 문서는 한국어 산문 + English identifier. 공개 응답 필드는 snake_case(기존 `CallResponse` 규약).

## Review Focus

1. 오프닝만 재생되고 사용자 발화가 없는 통화에 재진입 → `resumed: false`이고 오프닝을 다시 요청할 수 있어야 한다(Task 2·6).
2. run이 `RESOLVING`(턴 소진)인 통화에 재진입 → 같은 통화, `turns_remaining: 0`, `/end`가 정상 정산해야 한다(Task 2·4).
3. chat-svc가 run을 이미 닫은(COMPLETED/ABANDONED) 통화에 재진입 → 기존 통화를 접고 새 통화가 열려야 하며, 정산 없는 FREE_CHAT은 `request_exact_run_cleanup`으로 정리돼야 한다(Task 2).
4. 다른 회원의 `call_id`로 `GET /calls/{id}`·`/leave` → 404·204(무동작)로 정보가 새지 않아야 한다(Task 3·4).
5. `call_leave` 마커가 `GET /conversations/{id}/messages` 타임라인에서 `call_start`와 같은 system 행으로 깨지지 않고 나와야 한다(Task 3).

---

## Task 1: run 생존 판정 `chat_svc.run_liveness`

**Files:**
- Modify: `app/services/character/chat_svc.py` (`_run_usable` 근처, 764행 부근)
- Test: `tests/test_chat_svc.py` (`test_is_usable_branches` 옆)

**Interfaces:**
- Produces:
  ```python
  RunLivenessState = Literal["usable", "awaiting_finalize", "terminal", "unknown"]

  @dataclass(frozen=True)
  class RunLiveness:
      state: RunLivenessState
      turns_used: int | None      # body["turn"]["used"], 모르면 None
      turns_remaining: int | None # body["turn"]["remaining"], 모르면 None
      turn_limit: int | None      # body["chapter"]["turnLimit"], 모르면 None
      run_status: str | None      # body["chapter"]["status"], 모르면 None
      body: dict | None           # 원본 스냅샷(Task 4가 messages를 읽는다)

  def liveness_of(body: dict | None) -> RunLiveness      # 순수 함수
  async def run_liveness(member_id: int, run_id: str) -> RunLiveness  # _run_body 한 번
  ```
- 판정 규칙: `body is None` → `unknown`. `chapter.status == "ACTIVE"`이고 `remaining`이 None 또는 > 0 → `usable`. `ACTIVE`이고 `remaining == 0` 또는 `status == "RESOLVING"` → `awaiting_finalize`. 그 외(`COMPLETED`/`ABANDONED`/알 수 없는 문자열) → `terminal`. `_run_body`가 200이 아니면 None을 돌려주므로 404도 `unknown`이 된다 — **주의**: 기존 `_is_usable`은 404를 "못 쓴다"로 봤다. 이어하기에서는 404를 terminal로 보면 안 된다(chat-svc 일시 장애로 판을 접게 된다). `run_liveness`는 `_rest().get`을 직접 불러 `status_code == 404`만 `terminal`, 그 밖의 비-200·전송 실패는 `unknown`으로 구분한다.

- [ ] `tests/test_chat_svc.py`에 `test_liveness_of_pure_branches`(None→unknown, ACTIVE/3→usable, ACTIVE/0→awaiting_finalize, RESOLVING→awaiting_finalize, COMPLETED→terminal, ABANDONED→terminal, `turn.used`·`turnLimit` 투영)와 `test_run_liveness_transport_branches`(ConnectError→unknown, 404→terminal, 500→unknown, 200 body→liveness_of와 동일)를 `_injected(handler)` 패턴으로 먼저 쓴다.
- [ ] `uv run pytest -q tests/test_chat_svc.py -k liveness` → import 실패로 FAIL 확인.
- [ ] `RunLiveness`·`liveness_of`·`run_liveness`를 구현한다. `_run_usable`·`_is_usable`은 다른 호출자가 있으므로 그대로 두되, `_is_usable` 본문을 `liveness_of` 재사용으로 바꾸지 않는다(404 의미가 다르다).
- [ ] `uv run pytest -q tests/test_chat_svc.py` 전체 PASS.

## Task 2: `start_call` 재진입 정책과 `resumed`

**Files:**
- Modify: `app/services/conversation/service.py:294-460` (`start_call`)
- Modify: `app/api/schemas/conversation.py` (`CallResponse`)
- Modify: `app/api/routes/conversations.py:118-150` (`start`)
- Test: `tests/services/test_guest_limits.py`, `tests/services/test_call_finalization.py`, `tests/routes/test_conversations_api.py`

**Interfaces:**
- Consumes: Task 1 `chat_svc.run_liveness`.
- Produces:
  ```python
  @dataclass(frozen=True)
  class StartedCall:
      call: VideoChatting
      resumed: bool   # 기존 통화를 돌려줬고 run에 사용자 턴이 1개 이상일 때만 True

  async def start_or_resume_call(db, *, member_id, character_id) -> StartedCall
  async def start_call(db, *, member_id, character_id) -> VideoChatting  # = (await start_or_resume_call(...)).call, 기존 호출자·테스트 호환
  ```
  `CallResponse.resumed: bool = False`.
- 새 분기(기존 `existing is not None` 블록을 통째로 교체):
  ```python
  if existing is not None:
      # intent에 run이 없으면 오프닝 전 중복 요청이다 — 같은 통화.
      if intent is None or intent.run_id is None:
          return StartedCall(existing, resumed=False)
      old_run = await db.get(ChatRunFinalization, intent.run_id)
      if old_run.close_without_settlement and old_run.state != "succeeded":
          # 정리 대기 중인 run(포기·지난 정리) — 기존 경로: 접고 새 통화
          ...기존 코드 그대로(existing.status="ended", flush) → 아래 새 통화 생성으로 진행
      else:
          liveness = await chat_svc.run_liveness(member_id, intent.run_id)
          if liveness.state in ("usable", "awaiting_finalize", "unknown"):
              return StartedCall(existing, resumed=bool(liveness.turns_used))
          # terminal: chat-svc가 이미 닫았다. 정산 필요 여부는 turn_limit로 가른다(기존 규칙).
          chapter = <CharacterChapter where character_id, chapter_uid == old_run.chapter_uid>
          if chapter is not None and chapter.turn_limit is None:
              existing.status = "ended"; existing.ended_at = now
              await finalization.request_exact_run_cleanup(db, run_id=old_run.run_id)
              await db.commit()
              return await start_or_resume_call(db, member_id=member_id, character_id=character_id)
          if old_run.state != "succeeded":
              await finalization.request_run(db, run_id=old_run.run_id, force=True)
              await db.commit()
              ready = await finalization_worker.wait_for_pair(...)  # 기존 코드
              if not ready: raise _settlement_unavailable()
              return await start_or_resume_call(db, member_id=member_id, character_id=character_id)
          existing.status = "ended"; existing.ended_at = now; await db.flush()
  ```
  `spoken`(ChattingHistory user 카운트) 판정과 "`turn_limit is None`이면 무조건 새로"는 삭제한다. `run_liveness`는 DB 트랜잭션을 연 채 원격을 부르지 않도록, 기존 코드가 `cleanup_pending` 뒤에 `await db.commit()` 하던 관례를 따라 원격 조회 직전에 commit한다(pair lock은 트랜잭션 범위라 재획득: 조회 뒤 `_lock_call_pair` 다시 잡고 `existing`을 `finalization._call`로 재조회).

- [ ] `tests/services/test_guest_limits.py`: `test_reentering_after_talking_starts_a_new_call`을 `test_reentering_after_talking_resumes_the_same_call`로 바꾼다 — `_seed` 뒤 `start_call`, `finalization.create_call_intent`+`bind_call_run`(`tests/services/test_call_finalization.py::seed` 참고)으로 run-A를 묶고, `chat_svc._run_body`를 `{"chapter":{"status":"ACTIVE","turnLimit":10},"turn":{"used":3,"remaining":7}}`로 monkeypatch, 두 번째 `start_or_resume_call`이 `call.id == first.id`·`resumed is True`·`first.status == "active"`. `test_duplicate_request_before_talking_reuses_the_call`은 그대로(run 미바인딩 → `resumed False`) 두고 assert에 `resumed is False` 추가.
- [ ] `tests/services/test_call_finalization.py`: (a) `test_start_waits_for_pinned_prior_settlement_before_mission_stage`는 `_run_body`를 `{"chapter":{"status":"COMPLETED","turnLimit":10},"turn":{"used":10,"remaining":0}}`로 monkeypatch해 terminal 경로를 타게 유지한다(기대값 동일: 새 통화·mission_stage 2·finalize 요청 1회). (b) `test_start_resets_free_chat_with_pinned_unjudged_close`를 둘로 나눈다 — ACTIVE FREE_CHAT은 `later.id == call.id`·`requested == []`(이어하기); `_run_body`가 처음부터 `COMPLETED`를 주면 기존 기대(새 통화·close 1회·state idle). (c) 신규 `test_start_resumes_when_run_awaits_finalize`: `RESOLVING`/remaining 0 → 같은 통화, `resumed True`. (d) 신규 `test_start_resumes_optimistically_when_chat_svc_unreachable`: `_run_body`가 None → 같은 통화. (e) `test_start_supersedes_retired_unjudged_run_without_wait_recursion`·`test_pending_cleanup_prevents_new_call_until_remote_confirmation`은 그대로 PASS해야 한다.
- [ ] `uv run pytest -q tests/services/test_guest_limits.py tests/services/test_call_finalization.py` → 새 테스트 FAIL 확인.
- [ ] `StartedCall`·`start_or_resume_call` 구현, `start_call` 래퍼 유지, 라우트 `start`가 `start_or_resume_call`을 쓰고 `CallResponse(resumed=started.resumed, ...)`를 돌려준다. `resumed`면 201 대신 200을 줄지 고민하지 않는다 — 상태 코드는 201 유지(클라이언트 계약 최소 변경).
- [ ] `tests/routes/test_conversations_api.py`에 `test_start_call_marks_resumed_when_run_has_user_turns` 추가(라우트 경유, `_run_body` monkeypatch, 응답 `resumed` true/false 두 케이스).
- [ ] `uv run pytest -q tests/services tests/routes/test_conversations_api.py` PASS.

## Task 3: `POST /calls/{call_id}/leave`

**Files:**
- Modify: `app/services/conversation/service.py` (`abandon_call` 옆)
- Modify: `app/services/conversation/__init__.py` (export)
- Modify: `app/api/routes/conversations.py` (`abandon` 옆)
- Test: `tests/services/test_call_finalization.py`, `tests/routes/test_conversations_api.py`

**Interfaces:**
- Produces: `async def leave_call(db, *, member_id: int, call_id: int) -> None`. 라우트 `POST /api/v1/calls/{call_id}/leave` → 204.
- 동작: 소유자가 아니거나 없음 → 아무것도 안 함. `call.status != "active"` → 아무것도 안 함. 그 외 `_lock_call_pair` 뒤 `ChattingHistory(chatting_room_id=room.id, video_chatting_id=call.id, sender_type="system", message_type="call_leave", occurred_at=now)` 한 행 추가. 통화·intent·run 행은 건드리지 않는다. 같은 통화에 여러 번 불러도 마커가 여러 개 쌓이는 것은 허용(나갔다 들어온 횟수만큼).

- [ ] 서비스 테스트: (a) active 통화에 `leave_call` → `call.status == "active"`, intent `end_requested_at is None`, `ChatRunFinalization.close_without_settlement is False`, `call_leave` 행 1개. (b) 다른 member_id → 행 0개, 예외 없음. (c) ended 통화 → 행 0개.
- [ ] 라우트 테스트: 204, 미인증 401(기존 `get_required_member_id` 관례), 그리고 `GET /conversations/{id}/messages`가 `role == "system"`, `message_type == "call_leave"`, `call_id` 채워진 행을 돌려준다(Review Focus 5).
- [ ] FAIL 확인 → 구현 → PASS.

## Task 4: `GET /calls/{call_id}` 통화 조회

**Files:**
- Modify: `app/api/schemas/conversation.py` (`CallSessionMessage`, `CallSession`, `CallDetailResponse`)
- Modify: `app/services/conversation/service.py` (`read_call_detail`)
- Modify: `app/api/routes/conversations.py` (`GET /calls/{call_id}`)
- Test: `tests/routes/test_conversations_api.py`

**Interfaces:**
- Consumes: Task 1 `chat_svc.run_liveness`(`body`에서 messages), `finalization.read_call_state`, `relationship.get_stage`, `media_service.stage_result_video_url`, `chat_svc.free_chat_turn_count`(모두 `end` 라우트가 쓰는 것과 동일).
- Produces:
  ```python
  class CallSessionMessage(BaseModel):
      turn_no: int
      role: Literal["user", "character"]
      text: str

  class CallSession(BaseModel):
      run_status: str                 # chat-svc chapter.status 원문
      turns_used: Optional[int]
      turns_remaining: Optional[int]
      turn_limit: Optional[int]
      messages: list[CallSessionMessage]

  class CallDetailResponse(CallResponse):
      session: Optional[CallSession] = None

  @dataclass(frozen=True)
  class CallDetail:
      call: VideoChatting
      session: CallSession | None
      final_dialogue: str | None
      reason_codes: tuple[str, ...]

  async def read_call_detail(db, *, member_id, call_id) -> CallDetail  # 소유자 아님 → HTTPException 404
  ```
- `session`은 intent.run_id가 있고 `run_liveness(...).body`가 dict일 때만 채운다. `messages`는 body["messages"]에서 `turnNo`·`role`·`text`를 그대로 옮기고 그 외 role은 버린다. run 없음·`unknown` → `session: None`, 나머지 필드는 정상. 응답 상태는 200. `stage`·`result_video_url`·`final_dialogue`·`reason_codes`·`turn_count`는 `end` 라우트와 같은 방식으로 채운다(ended 통화에서 결과 화면 재조회가 가능해야 한다).

- [ ] 라우트 테스트 4개: (a) active 통화 + `_run_body` monkeypatch → `session.messages` 3개·`turns_used 1`·`run_status "ACTIVE"`·`resumed` 필드는 없음. (b) 다른 회원 → 404. (c) run 미바인딩 → `session is None`, 200. (d) ended 통화 + 저장된 settlement → `mission_cleared`·`final_dialogue`·`reason_codes`·`session` 전부 채워짐.
- [ ] FAIL 확인 → 구현 → PASS.

## Task 5: 대화 목록 `active_call`

**Files:**
- Modify: `app/api/schemas/conversation.py` (`ActiveCallSummary`, `ConversationRow.active_call`)
- Modify: `app/services/conversation/service.py:103-172` (`list_conversations`)
- Test: `tests/routes/test_conversations_api.py`

**Interfaces:**
- Produces: `class ActiveCallSummary(BaseModel): call_id: int; mission_stage: Optional[int]; started_at: datetime`. `ConversationRow.active_call: Optional[ActiveCallSummary] = None`.
- `list_conversations`의 room 루프에서 `VideoChatting.status == "active"`인 최신 행(`order_by(id.desc()).limit(1)`)을 읽어 dict로 넣는다. 기존 `pending_call`(`requested`) 조회와 별개. chat-svc 왕복 없음.

- [ ] 라우트 테스트: active 통화가 있는 캐릭터 행은 `active_call.call_id`가 채워지고 없는 행은 `null`. ended만 있으면 `null`.
- [ ] FAIL 확인 → 구현 → PASS. 기존 `test_conversations_api.py` 전체 PASS.

## Task 6: 오프닝 재생 차단 `OPENING_ALREADY_PLAYED`

**Files:**
- Modify: `app/api/routes/conversation_stream.py:734-780` (`stream_opening`, `ensure_run` 직후)
- Test: `tests/test_opening_stream.py`

**Interfaces:**
- Consumes: Task 1 `chat_svc.run_liveness`.
- `run_id`를 얻은 뒤 `liveness = await chat_svc.run_liveness(member_id, run_id)`; `liveness.turns_used`가 int이고 `> 0`이면 `_coded_error(status.HTTP_409_CONFLICT, "OPENING_ALREADY_PLAYED")`. `unknown`(None)이면 통과(기존 replay 경로가 처리).

- [ ] `test_opening_route_rejects_when_run_has_user_turns`: 기존 `test_opening_route_relays_canonical_output_without_persisting`의 monkeypatch 골격을 복사해 `chat_svc.run_liveness`를 `RunLiveness(state="usable", turns_used=2, ...)`로 바꾸고 409·`detail.code == "OPENING_ALREADY_PLAYED"`·업스트림 `open_opening` 미호출을 확인. 반대로 `turns_used=0`이면 기존 relay 테스트가 그대로 PASS해야 한다(기존 테스트들에 `run_liveness` monkeypatch 기본값 `turns_used=0`을 conftest fixture 없이 각 테스트에서 명시).
- [ ] FAIL 확인 → 구현 → `uv run pytest -q tests/test_opening_stream.py` PASS.

## Task 7: 계약 테스트 교체·문서·전체 검증

**Files:**
- Delete: `tests/test_non_resumable_call_contract.py`
- Create: `tests/test_resumable_call_contract.py`
- Modify: `docs/api-spec.html`(통화 표 279-280행 근처·상세 625행 근처), `llmwiki/decisions/ADR-0020-conversation-progression-ownership.md`(122행 재입장 서술에 2026-09-22 이어하기 결정 참조 추가), `llmwiki/log.md`·raw 카탈로그(기존 관례대로)
- Modify(chat-svc 저장소): `/Users/johnhuh619/projects/relationship-quest-chat/docs/agents/current-state.md` "영상통화 FREE_CHAT" 문단 — chat-svc 세션 규칙(접속마다 새 run)은 그대로이되, api-svc가 열린 통화 동안 같은 run을 재사용하므로 제품상 통화는 이어진다는 한 문장 추가. `docs/superpowers/specs/README.md` 결정 인덱스에 api-svc 설계 문서 링크 추가.

- [ ] `tests/test_resumable_call_contract.py`: `CallResponse.model_fields`에 `resumed`, `CallDetailResponse`에 `session`, `ConversationRow`에 `active_call`이 있고, `ChatStreamRequest`·`OpeningStreamRequest`에는 여전히 `call_id`가 없으며, `VideoChatting.__table__.c`에 `chat_svc_run_id`·`settlement_stage`·`result_video_url`·`final_dialogue`·`reason_codes`가 없고, `app/services/conversation/call_runtime.py`·`alembic/versions/043_resumable_video_call.py`가 없음을 고정. 라우트 표에 `POST /api/v1/calls/{call_id}/leave`·`GET /api/v1/calls/{call_id}`가 있음(`tests/test_api_surface_contract.py` 관례 확인 후 그쪽에 넣어도 됨).
- [ ] 문서 갱신: api-spec.html에 `resumed`·`GET /calls/{id}`·`/leave`·`active_call`·`OPENING_ALREADY_PLAYED`; ADR-0020(진행 소유권) 주석; chat-svc current-state 한 문장; llmwiki log/raw.
- [ ] `uv run pytest -q` 전체 PASS, `python scripts/llmwiki validate`, `python scripts/sync-agent-skills --check`(이전 계획 관례).
- [ ] chat-svc 저장소에서 `scripts/gate_all.sh`는 문서만 바뀌므로 생략 가능하나 `uv run ruff check`는 돌린다.
