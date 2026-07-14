# Character Chat 이식 Design — poc 채팅 코어를 backend2에 네이티브 이식

> 목표: character-chat-poc(개인 연구 레포)의 검증된 채팅 품질(비비안 v9 페르소나 + planner +
> 렌더러 + 프롬프트 빌더)을 backend2에 async 네이티브로 이식하고, frontend-and(안드로이드
> 에뮬레이터) 채팅 화면에서 실제 AI 응답을 E2E로 테스트한다.

## 1. 배경과 전략

- poc는 개인 연구 레포(계속 실험 중)이고 backend2는 팀 레포다. 패키지/경로/서브모듈 의존은
  금지 — 팀 빌드가 개인 레포에 의존하면 안 된다.
- 채택 전략: **하이브리드 이식**. poc의 순수 도메인 로직(검증됨)은 파일 단위 lift(임포트 경로만
  수정), 오케스트레이션·저장·LLM 클라이언트는 backend2 관례(async, AsyncSession, Pydantic v2)로
  재작성. 이식 후 코드는 팀 1급 코드 — 자동 sync 없음, poc 개선 반영은 수동 재이식.
- 이식 경계 규칙: **"poc 기본 설정으로 /chat 한 번 칠 때 실제로 실행되는 코드"만 이식.**
  실험 플래그 뒤(off)이거나 평가·저작·운영 도구는 전부 제외.

## 2. 확정 결정

| # | 결정 | 내용 |
|---|---|---|
| D1 | 통합 방식 | 하이브리드 이식 (domain lift + 오케스트레이션 재작성). 의존/vendor-sync 없음 |
| D2 | 서버 구조 | 서버 1개(backend2) = 앱 2개(안드로이드 지금, iOS=frontend2 이후). 클라이언트 중립 REST |
| D3 | 저장소 | backend2 Postgres `ChattingRoom`/`ChattingHistory` 직접 사용. **스키마 변경·마이그레이션 없음** |
| D4 | 1차 범위 | 최소 코어: 이력 로드 → planner → persona 렌더 → 프롬프트 조립 → LLM → 저장 |
| D5 | 페르소나 출처 | poc 현행 라이브 스펙 `vivian.persona.json`(ADR-0009 승격 v9 본) + minimal card를 `backend2/data/characters/`에 복사, Character row와 handle로 매핑 |
| D6 | chat LLM | env 스위치(`CHAT_LLM_PROVIDER`, 기본 `gemini`), 키 부재 시 stub 폴백 |
| D7 | planner LLM | 기본 grok non-reasoning(검증 구성 유지). 전환 검토는 poc 레포 별도 스펙(2026-07-15 planner-model-switch predesign)에서 진행 — 비블로킹, env로 추종 |
| D8 | 인증 | 로그인 전부 스킵. `get_optional_member_id` + `DEBUG=true`일 때 dev 멤버 get-or-create 폴백. `DEBUG=false`에서 토큰 없으면 401 |
| D9 | 엔드포인트 | `POST /api/v1/conversations/{character_ref}/messages` — 기존 conversations 리소스 확장 |
| D10 | planner ablation | 이식판은 planner off/실패 → `DEFAULT_PLAN`으로도 렌더러가 돌게 배선 (poc와 달리 렌더링이 planner 주입에 하드 게이트되지 않음) |

## 3. 이식 범위

### In — lift (순수 함수, 임포트 경로만 수정, 로직 무수정)

| poc 소스 | 대상 | 비고 |
|---|---|---|
| `domain/persona/spec.py` (111줄) | `app/services/character_chat/persona/spec.py` | PersonaSpec 스키마 — v9 파일 계약 |
| `domain/persona/renderer.py` (213줄) | 〃 `renderer.py` | 턴별 룰/exemplar 선택 — 품질 핵심 |
| `domain/persona/tags.py, drift.py, mapping.py, similarity.py` | 〃 | import closure 따라 필요분만 |
| `domain/prompt.py` PromptBuilder (547줄) | 〃 `prompt.py` | memory/relationship 섹션은 빈 입력으로 유지 |
| `domain/prompt_window.py` (61줄) | 〃 `prompt_window.py` | 프롬프트 → chat messages 변환 |
| `domain/character.py` (47줄) | 〃 `character.py` | 캐릭터 카드 타입 |

lift 파일 상단 docstring에 출처(character-chat-poc, 이식 일자, 원본 경로) 명기.

### In — 재작성 (backend2 async 관례)

| poc 원형 | 대상 | 변경점 |
|---|---|---|
| `application/turn_planner.py` (~150줄) | `app/services/character_chat/planner.py` | async화. 프롬프트 문안·출력 스키마·`DEFAULT_PLAN` degrade 계약은 byte 수준 유지. `max_retries=0`, 타임아웃 3.0s |
| `application/chat_turn.py` run() 기본 경로 (~80줄 상당) | 〃 `service.py` | async 오케스트레이션. 메모리/관계/스킬/월드/압축 분기 미이식 |
| `adapters/llm/openai_compatible.py` 패턴 | 〃 `llm/client.py` | `openai.AsyncOpenAI` 단일 클라이언트로 gemini/solar/grok/openai base_url 스위칭 + 구조화(`parse`) + stub |
| `adapters/character/persona_file.py`, `json_file.py` 패턴 | 〃 `persona/loader.py` | 파일 로드 + lru cache. handle → 파일 매핑 |

### Out — 이식하지 않음

- **평가 하네스**: poc `eval/` 전체 (scenario_runner, chat_eval, persona_judge, probes, reports)
- **페르소나 저작 파이프라인**: `reference/` 전체 — 결과물(v9 JSON)만 가져감
- **CLI**: `cli/`
- **메모리 계층**: memory store/extractor/index, embedding, consolidation, reindex,
  relational extraction, chromadb/pgvector
- **kill-switch off 기능**: recall scoring, relationship, skills routing, thinking routing,
  world/life_tick (poc 기본 off — "현행"에 미포함)
- **컨텍스트 압축**: compressor + token budget — 1차는 최근 N턴(`CONTEXT_TURN_LIMIT`, 기본 poc값)으로 대체
- **운영 인프라**: JSONL/OTel trace, scheduler, job_runner, session_boundary — backend2 로깅 관례로 대체
- **테스트 콘솔**: `/manual-test`, debug payload — 안드로이드 앱이 그 역할
- **스트리밍, 로그인/인증 연동**

## 4. API 계약 (클라이언트 중립 — iOS 재사용 전제)

```
POST /api/v1/conversations/{character_ref}/messages
```

- `character_ref`: 전부 숫자면 character id, 아니면 handle(예: `vivian`)로 해석.
  안드로이드가 현재 characterName만 보유 → 캐릭터 목록 조회 없이 바로 호출 가능.
- vivian `Character` row는 시드 스크립트(`scripts/seed_characters.py`)가 생성 — `Character.voice_id`가
  필수 FK라 Voice row 포함 get-or-create. 채팅 요청이 캐릭터를 자동 생성하지는 않는다(카탈로그
  오염 방지 — 시드는 명시적 1회 작업).
- Request: `{ "message": "<user text>" }` (min_length=1, 공백만 금지)
- Response `201 Created`:

```json
{
  "reply": "…",
  "message_id": 123,
  "room_id": 45,
  "model": "gemini-…",
  "audio_media_key": "",
  "video_media_key": ""
}
```

- `audio_media_key`/`video_media_key`: 안드로이드 `ChatReply` 계약 충족용. 1차는 항상 빈 문자열,
  서버가 안정 키를 내려주는 계약으로 예약.
- 에러: 404(캐릭터 없음), 401(`DEBUG=false` + 토큰 없음), 502(chat LLM 실패), 422(검증 실패).

### 대화방·이력 처리

- member×character `ChattingRoom` get-or-create — 첫 메시지에 자동 생성.
- user 턴 + assistant 턴을 `ChattingHistory`에 저장(sender_type user/character, message_type text),
  room의 `last_chatting_id` 갱신. 기존 `GET /conversations`·`GET …/messages`와 자동 정합.
- **영속화는 chat LLM 성공 이후에만** (poc invariant 유지): LLM 실패 시 유저 턴도 저장하지 않고
  502 — 클라이언트 재시도 시 중복 없음. 단일 트랜잭션으로 user+assistant 턴 커밋.

### dev 멤버 폴백 (D8)

- 토큰 없음 + `DEBUG=true` → handle 고정 dev 멤버(예: nickname `dev-tester`) get-or-create 후 진행.
- 토큰 있으면 정상 해석(기존 `get_optional_member_id`). 나중에 로그인 연동 시 서버 변경 불필요.

## 5. backend2 코드 구조

```
backend2/
├── app/
│   ├── api/routes/conversations.py        # POST …/messages 추가 (기존 파일 확장)
│   ├── api/schemas/conversation.py        # SendMessageRequest / SendMessageResponse 추가
│   ├── services/character_chat/
│   │   ├── __init__.py
│   │   ├── service.py                     # async 오케스트레이션 (재작성)
│   │   ├── planner.py                     # TurnPlanner async 포트
│   │   ├── llm/client.py                  # AsyncOpenAI 기반 provider 스위치 + stub
│   │   ├── persona/                       # lift: spec, renderer, tags, drift, …
│   │   │   └── loader.py                  # 페르소나/카드 파일 로더 (재작성)
│   │   ├── prompt.py                      # lift: PromptBuilder
│   │   ├── prompt_window.py               # lift
│   │   └── character.py                   # lift: 카드 타입
│   └── config.py                          # LLM/planner/컨텍스트 설정 추가
├── data/characters/
│   ├── vivian.persona.json                # poc 현행 라이브 스펙 복사 (v9 승격본)
│   └── vivian.card.minimal.json           # poc character.minimal.json 복사
├── scripts/seed_characters.py             # dev 시드: Voice + Character(handle=vivian) get-or-create
└── tests/services/character_chat/
```

- 신규 테이블·모델·alembic 마이그레이션 없음.
- config 추가 키: `CHAT_LLM_PROVIDER`(기본 gemini), `GEMINI_API_KEY/MODEL/BASE_URL`,
  `XAI_API_KEY`, `GROK_MODEL`, `XAI_BASE_URL`, `SOLAR_API_KEY/MODEL`, `OPENAI_API_KEY`,
  `PLANNER_ENABLED`(기본 true), `PLANNER_LLM_PROVIDER`(기본 grok), `PLANNER_LLM_MODEL`,
  `PLANNER_TIMEOUT_SECONDS`(3.0), `CONTEXT_TURN_LIMIT`, `CHARACTER_DATA_DIR`(기본 `data/characters`).
  `.env.example` 갱신 포함. 키 값은 poc `.env`에서 복사(커밋 금지).

## 6. 채팅 턴 플로우

```
요청 → member 해석(토큰 or dev 폴백) → character 해석(id/handle, 404)
→ ChattingRoom get-or-create → 최근 N턴 로드(ChattingHistory)
→ planner LLM (실패/off → DEFAULT_PLAN degrade, 예외 무전파)
→ compute_drift(최근 캐릭터 발화≤10) → persona render(순수 — plan.situation_tags 라우팅)
→ PromptBuilder.build_prompt_window → chat LLM 호출 (실패 → 502, 저장 없음)
→ user+assistant 턴 단일 트랜잭션 저장 + room.last_chatting_id 갱신
→ 201 응답 (reply, model, …)
```

- poc의 ThreadPoolExecutor 병렬화(planner ∥ 시맨틱 검색)는 미이식 — 메모리가 없어 순차 await로 충분.
- planner 소비: 기본 경로대로 `situation_tags`만. `emotion/skill/recall_hints`는 스키마 유지 + 로깅만
  (후속 기능 이식 시 그대로 켬).
- 관측: planner_ms/generation_ms/degrade 여부를 backend2 로거로 구조화 로깅
  (poc trace 이벤트의 최소 대체).

## 7. 안드로이드 (frontend-and)

- `core/network`에 Retrofit `ChatApi` 신설:
  `POST api/v1/conversations/{ref}/messages`, kotlinx.serialization DTO
  (`reply`, `audio_media_key`, `video_media_key`, `message_id`, `room_id`, `model` — unknown keys 무시 설정 기존 유지).
- `core/data`에 `RemoteChatGateway : ChatGateway` 구현, DI에서 `ScriptedChatGateway` 교체.
- `characterName` → handle 변환: 소문자화(`"Vivian"` → `vivian`). 서버는 handle 매칭.
- Authorization 헤더 없음(D8). baseUrl 무변경(디버그 `http://10.0.2.2:8000/`).
- `ChatReply` 모델 무변경 — 게이트웨이에서 매핑.

## 8. 테스트와 검증

1. **backend pytest** (stub LLM + aiosqlite, 기존 관례):
   - 방 get-or-create·이력 저장·last_chatting_id 갱신
   - LLM 실패 시 502 + 무저장 (invariant)
   - planner 실패 → DEFAULT_PLAN degrade로 정상 응답
   - dev 멤버 폴백 (DEBUG on/off 분기)
   - character_ref id/handle 해석, 404
   - lift한 renderer/prompt에 대해서는 poc 테스트 중 해당 범위 케이스를 선별 이식
2. **HTTP 스모크**: Docker Postgres + `alembic upgrade head`(기존 스키마) + `seed_characters.py`
   + uvicorn + 실 LLM 키로 curl 검증 (실제 비비안 voice 확인, planner_ms/generation_ms 로그 확인)
3. **E2E**: 에뮬레이터에서 앱 실행 → 채팅 화면 → 멀티턴 대화 확인. 대화 목록/이력 화면과의
   정합(기존 GET 엔드포인트) 확인.

## 9. 구현 중 확정할 검증 항목

1. `prompt.py`의 import closure — `context_budget.py`(21줄)/`token_count.py`(9줄)를 끌고 오는지
   확인, 필요 시 함께 lift.
2. renderer 입력 최소셋 — plan이 공급하는 필드 외 `relationship_band`(고정 `early`),
   `exemplar_rotation`(턴 수) 등 이식판 고정값 확정.
3. gemini OpenAI 호환 엔드포인트에서 구조화 `parse` 동작 여부 — planner를 gemini로 돌릴 일이
   생기기 전 확인만 (기본은 grok이라 비블로킹).
4. `vivian.persona.json`(v9 승격본)이 lift한 spec.py로 그대로 로드되는지 (스키마 버전 정합).
   poc 로더 기본 해석은 `{character_id}.persona.json` — 이식판 loader도 같은 네이밍 규칙 유지.

## 10. Out of Scope / 후속

- 메모리 계층·recall·relationship·skills·world — poc에서 검증 완료되는 것부터 단계 이식
- 컨텍스트 압축(장기 대화), 스트리밍 응답, 미디어 키 실값
- 로그인 연동(토큰만 실으면 됨 — 서버 준비 완료 상태로 종료)
- planner 모델 전환(grok → gemini flash) — poc 레포 별도 스펙 진행 중, env로 추종
- iOS(frontend2) 연결 — 본 API 계약 그대로 사용

## 11. 참조

- poc ADR-0009 (v9 페르소나 승격 — 이식 대상 페르소나의 검증 근거)
- poc ADR-0010 (gemini chat 전환 + planner grok 고정 근거)
- poc ADR-0005 (구조화 출력 포트 계약 — planner 재작성 시 준수)
- poc `llmwiki/code/flows/chat-turn-runtime.md` (기본 경로 정의)
- frontend-and `docs/superpowers/specs/2026-07-12-frontend2-android-port-design.md` (앱 계약 배경)

## 12. 증보 (v1.1): 응답 버블 분절

> 2026-07-15 확정. 근거: 모델이 자연 생성하는 문단(\n\n)을 별도 버블로 나눠 메신저처럼 표시.

| # | 결정 | 내용 |
|---|---|---|
| D11 | 분절 위치 | **백엔드** — 세그먼트당 `ChattingHistory` 행 저장. 이력 GET 자동 정합 + iOS 재사용. 프론트 분절은 이력 불일치로 기각 |
| D12 | 분절 규칙 | 연속 개행 2개 이상(`\n{2,}`)에서 분리. 단일 개행은 버블 내 유지. 각 세그먼트 strip, 빈 세그먼트 제거, 전부 비면 원문 1개 유지. 순수 함수 `segmentation.split_reply()` — batch/스트리밍 공용 |
| D13 | 응답 계약 | `reply`/`message_id` → **`replies: [{message_id, reply}]` 배열로 교체** (배포 전이므로 병행 없음). `room_id/model/audio_media_key/video_media_key` 톱레벨 유지 |
| D14 | 프론트 표시 | 세그먼트 **순차 append, 버블 간 400ms 딜레이** (isSending은 루프 종료까지 유지) |
| D15 | 스트리밍 예약 | 스트리밍 전환 시 같은 규칙을 증분 적용(\n\n 경계 flush + 세그먼트 단위 저장). 계약·저장 모델 불변. invariant의 세그먼트 단위 재정의는 스트리밍 스펙에서 |

- `room.last_chatting_id` = 마지막 세그먼트. 저장 invariant(LLM 성공 후에만) 불변 — 세그먼트 전체가 단일 트랜잭션.
- 컨텍스트 로드 시 연속 assistant 턴이 그대로 들어가 모델이 분절 스타일을 모방(의도된 효과).
