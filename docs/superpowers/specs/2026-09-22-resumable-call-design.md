# 통화 이어하기(resumable call) 설계

- 작성일: 2026-09-22
- 소유: api-svc. chat-svc는 코드 변경 없이 기존 run 영속성을 그대로 쓴다.
- 대체하는 결정: `2026-08-31-clean-uid-stage-rollout-without-call-resume-design.md`의
  "통화 재진입은 새 도전으로 시작한다"와 `2026-09-07-durable-finalization-design.md`의
  "통화 이어하기는 추가하지 않는다". 두 문서의 나머지(UID·스테이지·durable finalization)는
  그대로 유효하다.

## 결정 요약

사용자가 통화 화면을 이탈해도 그 통화의 run이 `/finalize`(정산) 또는 명시적 포기로 끝나지
않았다면 통화는 `active`로 남고, 다음 진입은 **같은 `call_id`·같은 run**으로 돌아간다. 지난
대화는 조회 가능하며, 남은 턴을 이어서 쓰고 `/end`로 정산까지 갈 수 있다. 통화가 끝나는
경로는 셋뿐이다: `POST /calls/{id}/end`(정산), `POST /calls/{id}/abandon`(명시적 포기),
그리고 chat-svc 쪽에서 run이 이미 terminal(COMPLETED/ABANDONED)이 된 경우의 정리.

기한은 두지 않는다. 사흘 뒤에 들어와도 여섯 턴째 한가운데로 돌아간다 — 지금 클라이언트
주석이 버그로 서술하는 바로 그 동작이 이번에는 제품 의도다.

## 왜 chat-svc는 바꾸지 않는가

- 게이트 챕터 run은 owner×character당 하나의 열린 run(`uq_chapter_runs_open`)으로
  PostgreSQL에 영속되고, 프로세스 재시작·연결 끊김과 무관하게 `ACTIVE`/`RESOLVING`으로
  남는다. `GET /v1/runs/{runId}`가 `messages`(전체 전사)·`turn.used/remaining`·
  `chapter.status`를 내준다.
- FREE_CHAT run은 chat-svc 세션 생성 때마다 새로 열리지만, api-svc가 통화를 `active`로
  유지하는 동안은 `_bound_call_run`이 intent에 묶인 run을 재사용하므로 새 세션을 열지
  않는다. chat-svc의 "접속은 늘 새 run" 규칙은 그대로다.
- 끊긴 SSE 도중의 generation job은 chat-svc의 expired-generation sweep이 회수하고, api-svc
  `reconcile_turns`가 원장을 맞춘다. 재진입 시 새 조치가 필요 없다.
- 준비된 오프닝을 새 회선이 다시 열면 chat-svc는 `READY_SPEAK`로 첫 마디를 다시 읽어 준다.
  이어하기에서는 첫 마디를 다시 재생하지 않으므로 api-svc가 오프닝 요청을 차단한다(아래).

## api-svc 변경

### 1. `start_call` 재진입 정책 (`app/services/conversation/service.py`)

같은 회원·캐릭터의 `active` 통화가 있을 때:

| 상황 | 동작 |
|---|---|
| intent에 run이 아직 없음(오프닝 전 재시도) | 기존 통화 반환(지금과 같음) |
| run이 `ACTIVE`(남은 턴 > 0) | **기존 통화 반환, `resumed: true`** |
| run이 `ACTIVE`(남은 턴 0) 또는 `RESOLVING` | **기존 통화 반환, `resumed: true`** — 클라이언트는 발화 없이 `/end`만 가능 |
| run이 우리 원장에서 이미 정산 완료(`succeeded`, 턴 소진 자동 정산)인데 `/end`를 안 누르고 나감 | **기존 통화 반환, `resumed: true`** — chat-svc를 묻지 않음. `/end`가 저장된 결과를 돌려줘 결과 화면을 본다 |
| run이 terminal(COMPLETED/ABANDONED) 또는 정리(`close_without_settlement`) 대기 중 | 지금과 같이 기존 통화를 닫고 정리·정산 대기 뒤 새 통화 |
| `CALL_FINALIZATION_IN_PROGRESS` | 지금과 같이 409 |
| chat-svc 조회 실패 | 낙관적으로 기존 통화 반환. `resumed`는 우리 DB에 이 통화 동안 사용자 발화가 기록됐는지로 판정한다. run 상태는 다음 발화·종료에서 다시 검증된다 |

지금의 "한 마디라도 했으면 새 판" 분기(`spoken` 카운트)와 `turn_limit is None`이면 FREE_CHAT을
접고 새로 여는 분기는 삭제한다. run 상태 판별은 우리 원장(정산 완료·정리 대기)이 먼저이고,
모를 때만 `chat_svc.run_liveness`(`usable`/`awaiting_finalize`/`terminal`/`unknown`, `RUN_NOT_FOUND` 404만
terminal, 모양이 깨진 응답은 unknown)로 한다. 원격 조회 동안 pair lock을 잡지 않으며, 돌아와서
통화·intent·run을 다시 읽는다 — 그 사이 `/end`가 접수됐으면 409다.
`mission_stage`는 통화 시작 시점 값이 그대로 남는다(변경 없음). 게스트 통화 횟수는 새 행이
생길 때만 늘어나므로 이어하기는 횟수를 쓰지 않는다. 마지막 허용 통화도 재진입할 수 있도록
한도 검사는 기존 통화 재사용 판단 뒤, 새 행을 만들기 직전에 한다.

### 2. 조회 API

**`GET /api/v1/calls/{call_id}`** (신규) — 소유자만, 아니면 404.

```json
{
  "call_id": 123, "status": "active", "started_at": "...", "ended_at": null,
  "mission_stage": 1, "mission_cleared": null, "stage": 0, "turn_count": 7,
  "session": {
    "run_status": "ACTIVE",
    "turns_used": 6, "turns_remaining": 4, "turn_limit": 10,
    "messages": [
      {"turn_no": 0, "role": "character", "text": "..."},
      {"turn_no": 1, "role": "user", "text": "..."},
      {"turn_no": 1, "role": "character", "text": "..."}
    ]
  }
}
```

`session`은 intent에 묶인 run을 chat-svc `GET /v1/runs/{runId}`로 읽어 채운다. run이 없거나
chat-svc를 못 읽으면 `null`이고 나머지 통화 필드는 정상 응답한다. 끝난 통화도 전사를 돌려준다
(조회 요구). 전사의 정본은 chat-svc run이므로 api-svc에 복사본을 만들지 않는다.

**`ConversationRow.active_call`** (신규, nullable) — 목록에서 "이어하기" 표시용.
`{"call_id", "mission_stage", "started_at"}`만 로컬 DB에서 채운다. 턴 수는 chat-svc 왕복이
필요하므로 목록에 싣지 않고 `GET /calls/{id}`에 둔다.

**`CallResponse.resumed`** (신규, bool, 기본 false) — 시작 응답에서 이어하기 여부를 알린다.
클라이언트는 `resumed`면 오프닝을 요청하지 않고 `GET /calls/{id}`로 전사를 받아 그린 뒤
사용자 입력부터 이어간다.

### 3. 오프닝 차단

`POST /conversations/{ref}/opening:stream`은 `ensure_run`이 돌려준 run의 `turn.used > 0`이면
`409 OPENING_ALREADY_PLAYED`로 거절한다. 이어하기에서 첫 마디를 다시 읽지 않기 위한
서버 쪽 가드다. 첫 마디만 있고 사용자 발화가 없는 run(`turn.used == 0`)은 지금처럼
chat-svc의 `READY_REPLAY`/`READY_SPEAK` 경로를 탄다.

### 4. 이탈(`/leave`)과 포기(`/abandon`)

**`POST /api/v1/calls/{call_id}/leave`** (신규, 204) — 통화 화면 이탈. 통화는 `active`로,
run은 열린 채로 남는다. 서버는 `ChattingHistory`에 `message_type="call_leave"` system 마커를
남겨 타임라인에 "나갔다 들어왔다"가 보이게 하고, 그 외 상태는 건드리지 않는다. 소유자가
아니거나 이미 끝난 통화면 아무것도 하지 않고 204다(멱등). 클라이언트는 응답을 기다리지
않는다 — 호출이 유실돼도 다음 진입은 같은 통화로 돌아가므로 데이터가 깨지지 않는다.

**`POST /api/v1/calls/{call_id}/abandon`** — 명시적 포기로 남긴다. 게이트 챕터는 chat-svc
`/abandon`(ABANDONED, 재도전 가능), FREE_CHAT은 `/end`(COMPLETED)로 지금과 같다. 달라지는
것은 클라이언트가 단순 이탈(뒤로가기·앱 종료)에서는 `/leave`를, "포기" 동작에서만
`/abandon`을 부른다는 점이다.

### 5. 정산·종료

`POST /calls/{id}/end`의 정상 정산 계약은 유지한다(소실 run의 종료 실패는 §6-1). 재진입한 통화에서 남은 턴을 쓰고 부르든, `RESOLVING`
상태에서 바로 부르든 durable finalization이 그대로 처리한다. 결과 화면·`stage`·
`result_video_url` 계약도 그대로다.

### 6. 스키마

api-svc 마이그레이션 없음. 통화↔run 바인딩은 `call_finalization_intent.run_id`,
턴↔통화는 `chat_stream_turn.video_chatting_id`가 이미 있다. 2026-08-31 문서가 금지했던
`video_chatting.chat_svc_run_id` 등의 스냅숏 컬럼은 이번에도 추가하지 않는다.

### 6-1. 통화가 오래 살면서 노출이 커진 기존 결함 두 가지 (리뷰에서 발견, 함께 고침)

**묶인 run 보호.** 발화마다 `_bound_call_run`이 통화에 묶인 run을 되찾는데, 예전에는
chat-svc 5xx·타임아웃 한 번에 "못 쓴다"로 보고 `_open_run`으로 떨어져 새 세션을 열었고(FREE_CHAT은
chat-svc가 지난 run을 자동으로 닫음), `bind_call_run`이 intent를 새 run으로 조용히 갈아 끼워 방금
본 전사가 고아가 됐다. 이제 통화에 묶인 run이 있으면 **다른 run을 절대 열지 않는다**:
원장의 정산·정리 상태를 먼저 읽고, 원장이 답하지 못하면 `run_liveness`를 사용한다.
`usable`·`unknown`이면 묶인 run을 그대로 쓰고, `awaiting_finalize`면
`409 CALL_RUN_EXHAUSTED`(클라이언트는 `/end`만), `terminal`이면 `409 CALL_RUN_CLOSED`(다음
`start_call`이 정리)로 거절한다. `bind_call_run`은 옛 run이 확실히 `terminal`일 때만 재바인딩하고
`unknown`이면 `CALL_RUN_CONFLICT`다(안전 쪽으로 실패). 정상 클라이언트 흐름(남은 턴 0이면 입력
닫음)에서도 서버 상태가 바뀔 수 있으므로 두 409를 처리해야 한다. 바인딩 DB 조회 자체가
실패하면 `503 CALL_RUN_LOOKUP_UNAVAILABLE`와 `Retry-After: 1`을 반환하며 새 run을 열지 않는다.

**404 run의 은퇴.** 정산·정리 워커는 404와 전송 실패를 같은 `RUN_UNAVAILABLE`로 무한 재시도했고,
그동안 그 회원·캐릭터 쌍은 `start_call`마다 503을 받아 통화를 못 걸었다. 이제 chat-svc의
`404`와 `detail.error.code="RUN_NOT_FOUND"`가 모두 일치할 때만 `run_is_gone`으로 소실을
관찰한다. 일반 라우터 404·5xx·전송 실패는 소실의 근거가 아니다. **연속 3회 이상, 첫
관찰로부터 120초 이상** 관찰되면 `record_run_gone`이 판정 없이 작업을 은퇴시킨다
(`state=idle`, `close_without_settlement=True`, `last_error_code="RUN_GONE"`). 실제 은퇴가
커밋된 뒤에만 error 로그를 남긴다.

은퇴는 api-svc의 정산·정리 작업을 끝내는 것이다. run·통화·intent·기존 대화 행은 보존한다.
연결된 통화는 `ended`로 닫아 새 통화를 시작할 수 있게 한다. 이미 접수한 `/end`의
`end_requested_at`은 보존하고 `completed_at`은 채우지 않는다. `mission_cleared`·정산 결과·
관계 단계도 만들거나 바꾸지 않는다. 이 통화의 `/end`는 대기 중인 요청을 포함해
`409 CALL_RUN_CLOSED`를 반환한다. 정상 완료로 응답하거나 503 재시도를 계속 요구하지 않는다.

카운트는 스키마 추가 없이 `last_error_code`의 `RUN_GONE_<n>_<epoch>`에 저장한다. 워커의
이전 claim 대신 잠긴 원장 행을 읽고, PostgreSQL에서는 DB 시각으로 120초를 계산한다.
run이 다시 읽히면 후속 원격 요청 전에 관찰 기록을 지우며, 일반 오류가 끼어도 연속 조건은
끊긴다. lease가 만료됐거나 다른 워커가 정산을 반영했으면 옛 관찰은 아무것도 바꾸지 못한다.
generation 복구가 아직 대기 중이어도 정확한 run의 소실을 확인하므로, 복구 대기가 소실
처리를 영원히 가로막지 않는다. 일반 `ABANDONED` 응답만으로 이미 접수한 `/end`를 판정 없이 끝내지 않는 보호는 유지한다.

### 7. 테스트·문서

- `tests/test_non_resumable_call_contract.py` 삭제. 대신 `resumed`·`session`·`active_call`
  계약과 "스냅숏 컬럼·`call_runtime.py`는 여전히 없다"를 고정하는 테스트로 교체.
- `tests/services/test_guest_limits.py::test_reentering_after_talking_starts_a_new_call`은
  "한 마디 한 뒤 재진입하면 같은 통화·같은 run"으로 뒤집는다. terminal run이면 새 통화,
  오프닝 전 중복 요청은 같은 통화 — 두 케이스는 유지.
- `start_call` 분기표 전부, `GET /calls/{id}`(소유자 아님 404, run 없음 `session: null`,
  chat-svc 실패 시 `session: null`), 오프닝 409, 목록 `active_call`을 격리 테스트로 고정.
- `docs/api-spec.html`, `llmwiki/decisions/ADR-0020(진행 소유권)`의 "자기 원장으로 재입장을 막는다"
  서술, chat-svc `docs/agents/current-state.md`의 "재개 없음" 문장(chat-svc 세션 규칙은 그대로
  이되 api-svc 통화는 이어진다는 주석)을 갱신.

## 클라이언트 계약 (이번 구현 범위 밖, 후속)

1. 통화 화면 이탈 시 `POST /calls/{id}/leave`를 부른다(응답 대기 없음). `/abandon`은 "포기"
   동작에서만 부른다.
2. `POST /conversations/{id}/calls` 응답의 `resumed`가 true면 `GET /calls/{id}`로 전사를
   받아 그리고 `opening:stream`을 건너뛴다.
3. `turns_remaining == 0` 또는 `run_status != "ACTIVE"`이면 입력을 닫고 종료(정산)만
   보여 준다(자동 정산이 끝난 판은 `COMPLETED`로 돌아온다).
4. 대화 목록의 `active_call`로 이어하기 배지를 그린다.

## 위험과 한계

- 오래된 run은 시작 시점 콘텐츠 스냅숏(persona·프로필)으로 계속 돈다. 릴리스 publish가
  진행 중 run을 바꾸지 않는 chat-svc 규칙과 같다.
- 클라이언트 배포 전에는 지금처럼 이탈 시 abandon이 나가므로 이어하기가 실제로 발생하지
  않는다. 서버 변경은 그 자체로는 사용자 동작을 바꾸지 않는다(안전한 선배포).
- chat-svc 조회 실패 시 낙관적으로 이어하므로, run이 이미 닫힌 상태였다면 첫 발화가
  다시 조회한 상태에 따라 `CALL_RUN_CLOSED` 또는 일시적 업스트림 오류로 실패할 수 있다.
  조회 실패를 근거로 새 run을 열지는 않는다.
