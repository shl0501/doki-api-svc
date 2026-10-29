# api-svc 기술 부채 대장

조사일 2026-09-06, HEAD `439eb53`. chat-svc `docs/tech-debt.md` 와 같은 규약을 쓴다 — 항목마다
근거 경로를 적어 처리할 때 다시 조사하지 않게 하고, 상태는 `미착수` / `진행` / `완료(커밋)` 으로
갱신한다. 처리한 항목은 지우지 말고 완료 표시만 한다.

## S. 설정과 상수 — 2026-09-29 전수조사에서 남긴 것

하드코딩 설정값 전수조사(결정은 `llmwiki/decisions/ADR-0026-app-settings-store.md`,
`ADR-0027-legal-ai-processor-disclosure.md`)에서 **하지 않기로 했거나 범위 밖으로 둔 것**이다.
조사 시점의 HEAD 는 `89f8383` 이다.

| # | 대상 | 조치 | 근거 | 상태 |
|---|---|---|---|---|
| S1 | 배포 잡이 매번 덮어쓰는 콘텐츠 값. 성인 캐릭터·게시글·쇼츠 id 목록, 대표 사진 선택, 스테이지 소개 문구와 패널 | 백오피스에 쓰기 경로가 생기면 DB 를 정본으로 돌리고 잡을 뺀다 | `scripts/set_audience_flags.py:37-82`, `scripts/set_profile_photos.py:40-42`, `scripts/load_stage_intro_panels.py:23-223`. 컬럼은 DB 에 있는데 운영자가 고쳐도 다음 배포에 되돌아간다 | 미착수 |
| S2 | 스테이지 소개 패널의 이미지가 `image_url` 에 옛 CDN 의 절대 주소 모양으로 적힌다 | 묶음 파일·시드가 그림을 가리키는 이름을 주소가 아닌 것으로 바꾸고 컬럼 이름을 고친다(시드 번들을 다시 뽑을 때) | 응답에는 더 나가지 않는다 — 2026-10-08 부터 사진은 `image_media_id` 의 파일 키로 주소를 만든다(ADR-0032, `scripts/story_card_images.py`). `image_url` 은 원천 이름으로만 남았고, 이름 모양이 옛 호스트를 담고 있는 것이 남은 부채다 | 일부 해소 |
| S3 | 클립 분류의 기준이 둘이다 | 한쪽을 정본으로 정한다 | 코드의 `app/services/character/clip_taxonomy.py:22-100`(`USE_WHEN`)과 DB 의 `character_clip.action_category`(migration 094 가 채움) | 미착수 |
| S4 | `character_stage.unlock_rule` 컬럼을 쓰지 않는다 | 쓰거나 지운다. D1 과 함께 본다 | 해금 규칙은 `app/api/routes/characters.py` 가 "다음 단계 = 지금 + 1"로 갖는다. 컬럼은 `app/models/character/character_stage.py` | 미착수 |
| S5 | 잠긴 사진의 원본 주소가 통화 중 사진 계획으로 나간다 | 가림 처리한 variant 를 만들어 잠긴 사람에게 그 주소만 준다 | `app/services/character/photo_plan.py` 의 주석이 제품 결정이라고 적는다. 사진 목록 경로는 반대로 주소를 비운다. CONTRACT-0001 에 충돌 표시가 있다 | **완료** — 2026-10-08 부터 잠긴 사진은 흐린 사본만 간다(ADR-0032). 2026-10-29 비스트림 `POST /messages` 은퇴로 사진 계획(`photo_plan`) 자체를 지웠다 |
| S6 | 사용자에게 보이는 글이 한국어로 코드에 박혀 있다. 오류 메시지, 결제 메일, 게스트 표시 이름, 크레딧 내역 사유 | 별도 계획으로 다국어 카탈로그를 설계한다 | 제품은 `ko`·`en`·`ja` 를 지원한다. 대표 위치는 `app/services/payment/email.py`, `app/services/character/chat_svc.py`(`GUEST_DISPLAY_NAME`), `app/services/credit/ledger.py`(`TX_*`). 오류 응답은 `code` 가 계약이라 앱이 번역할 수 있다 | 미착수(별도 계획) |
| S7 | 설정 검증에 빠진 부등식 | 검증을 더하거나 기본값을 맞춘다 | `CHAT_STREAM_RELAY_MAX_BYTES`(기본 65,536)가 `CHAT_STREAM_MAX_FRAME_BYTES`(기본 262,144)보다 작다. bounded relay 를 켜면 64KiB 를 넘는 프레임에서 relay 가 떨어진다는 보고가 있다(`app/services/chat_stream/relay_observer.py`, 동작은 확인하지 않았다). 조회 동시성(`retrieval.MAX_LOOKUP_CONCURRENCY`)과 lane 크기의 관계는 `tests/test_worker_timing.py` 가 기본값에서만 본다 | 미착수(사용자 보류) |
| S8 | 코드의 기본 인자가 설정 기본값을 복제한다 | 기본 인자를 없애고 늘 설정에서 받는다 | `app/services/chat_stream/relay_observer.py:21-35`, `app/services/common/capacity.py`. lifespan 이 설정을 넘기므로 지금은 어긋나지 않는다 | 미착수(사용자 보류) |
| S9 | `EVENT_LOG_ENABLED` 의 기본값은 켜짐인데 주석 두 곳이 기본 꺼짐이라고 적는다 | 주석을 고친다 | `app/config.py`, `app/main.py` | 미착수(사용자 보류) |
| S10 | `CHAT_SVC_TURN_TIMEOUT_SECONDS` 하나가 여러 역할을 한다. 턴 타임아웃, 묶이지 않은 턴의 stale 기준, `/end` 대기, pair-barrier 대기 | 역할마다 설정을 나누고 "턴 타임아웃 이상"을 검증한다 | `app/services/chat_stream/ledger.py`, `app/api/routes/conversation_stream.py`, `app/services/conversation/service.py` | 미착수(사용자 보류) |
| S11 | 진단 기록 경로를 `Settings` 를 거치지 않고 읽는다 | `Settings` 필드로 옮긴다 | `ADMISSION_PHASE_LOG`(`app/services/common/admission_phases.py`), `COMMAND_STAGE_LOG`(`app/services/common/command_stages.py`). `.env.example` 에도 없다 | 미착수(사용자 보류) |
| S12 | 배경 루프의 시간 값을 환경 설정으로 빼지 않았다 | 용량 시험을 할 때 입력과 여유분만 설정으로 뺀다. lease 는 계산값으로 둔다 | 값은 `app/services/common/worker_timing.py` 에 모았고 관계는 `tests/test_worker_timing.py` 가 고정한다 | 미착수(용량 시험 때) |
| S13 | 추천 발화의 동시 처리 수가 fleet 예산에 없다 | fleet manifest 의 형식을 늘리고 chat-svc 의 용량 측정 스크립트와 함께 바꾼다 | `CHAT_REPLY_SUGGESTIONS_MAX_ACTIVE` 는 환경 설정이다. manifest 에 필드를 더하면 부팅 검증(`app/services/common/fleet_startup.py`)이 필드 없는 manifest 를 거절한다. 추천 발화는 이미 예산에 잡힌 REST 풀을 쓴다 | 미착수 |
| S14 | 업스트림 스트림의 유휴 읽기 상한이 기본으로 비어 있다 | chat-svc 의 keepalive 가 모든 구간에서 끊기지 않는지 확인하고 기본값을 준다 | `CHAT_STREAM_IDLE_READ_TIMEOUT_SECONDS`. chat-svc 는 이벤트 루프에서 10초마다 keepalive 를 보낸다(`chat-svc/src/relationship_quest_chat/adapters/http/generation_sse.py`). DB 조회가 멈춘 동안에도 나가는지는 확인하지 않았다 | 미착수 |
| S15 | 웹 전용 API 프로세스(`app/web_main.py`)가 배포되지 않고 웹 클라이언트도 부르지 않는다 | 분리 배포할 계획이 있으면 둔다. 없으면 지운다 | `deploy/roles.yaml` 은 `api` 역할만 선언한다. 웹은 `API_BASE_URL` 하나로 앱 API 를 부른다. 로컬 compose 에서만 뜬다 | 미착수(제품 결정) |
| S16 | `POST /api/v1/speech/transcribe` 를 부르는 클라이언트를 찾지 못했다 | 옛 앱 빌드가 부르는지 확인하고 지운다 | 받아쓰기는 voice-svc 가 게이트웨이 소켓으로 한다(streaming-gateway decisions 13). WEB·iOS·AND 전수 확인 — 호출자 없음(iOS 호출 코드는 2026-09-16 `e7b9524` 에서 삭제됨) | **완료(2026-10-14)** — 라우트·서비스·`STT_*` 설정·테스트 삭제 |
| S17 | `chat.turn` 기록의 `path`·`model`·`followup` 이 값 하나로 굳었다 | 읽는 대시보드나 질의가 있는지 확인하고 정리한다 | `app/services/character_chat/service.py`. 로컬 생성 경로를 지운 뒤로 늘 `"chat-svc"`·`"chat-svc"`·`null` 이다 | **해소(2026-10-29)** — `chat.turn` 을 남기던 비스트림 `POST /messages` 를 은퇴해 새 기록이 생기지 않는다. 이미 남은 행을 읽는 대시보드·질의 확인은 하지 않았다 |
| S18 | 간헐적으로 실패하는 테스트 | 원인을 찾는다 | `tests/test_call_finalization_worker.py` 의 `test_confirmed_gone_run_retires_unjudged_after_repeated_404[force]` 와 `test_mixed_runs_and_http_waiters_share_fixed_execution_max`. 전체 스위트 부하에서 가끔 실패한다. 뒤의 것은 단독으로 돌리면 `89f8383` 이후 커밋에서도 실패했다 | 미착수 |
| S19 | 다른 서비스의 사실을 이 서비스의 설정이 적는다 | 어느 서비스든 AI 업체나 등급을 바꾸면 사람이 이 값을 맞춘다 | `LEGAL_AI_PROVIDERS`, `GEMINI_DATA_USE_MODE`, `FISH_DATA_USE_MODE`. 이 서비스는 chat-svc·voice-svc·streaming-gateway 의 설정을 읽지 못한다(ADR-0027) | 열려 있음 |
| S20 | Fish Audio 유료 플랜이 요청 내용을 보관하지 않는다는 근거가 제품 안내 글뿐이다 | 유료 플랜의 계약 조건을 확인한다. 다르면 약관 문구를 고쳐 새 버전을 낸다 | ADR-0027 의 충돌 표시 | 미착수(사용자 확인) |

클라이언트 쪽 후속은 이 저장소의 일이 아니지만 여기서 비롯했다.

- 앱이 게스트 한도를 자체 상수로 갖는다. `GET /api/v1/app/config` 의 `guest.call_limit`, `guest.shorts_limit` 을 읽게 한다.
- 앱이 사진 해금을 붙일 때 `Idempotency-Key` 와 `expected_credit_price` 를 보낸다.
- 자가 취소 기간이 지난 결제의 안내를 `SELF_CANCEL_WINDOW_EXPIRED` 코드로 처리한다.
- Android 는 access 토큰이 만료되면 refresh 하지 않는다. iOS 는 대화·통화 API 에서만 한다.

## D. 제품 판단 필요 — 결정 뒤 실행

| # | 대상 | 조치 | 근거 | 상태 |
|---|---|---|---|---|
| D1 | 관계 진행의 저장 정본이 **배열 위치 정수**(`member_character.stage`)다. 챕터 UID 집합으로 바꾼다 | 아래 상세 | 아래 상세 | 미착수 |

### D1. 진행 정본을 위치 정수에서 챕터 UID 집합으로

**지금 모양.** ADR-0020 이 관계 진행의 정본을 api-svc 로 옮겼는데, 저장되는 값은 회원×캐릭터당
정수 하나(`member_character.stage`)이고 그 의미는 "게이트 챕터 배열에서의 위치"다.

- 쓰기: `app/services/character/relationship.py:156` `apply_settlement` 가 정산된 챕터 UID 를
  `chapter_catalog.gated_index`(`app/services/character/chapter_catalog.py:43`)로 배열 인덱스로
  바꿔 `advance_stage(to_stage=index + 1)`(`relationship.py:226`)로 저장한다.
- 읽기: `chapter_catalog.chapter_for_stage`(`chapter_catalog.py:22`)가 `stage` 를 다시
  배열 인덱스로 써 `gated[stage]` 를 "지금 열 챕터"로 돌려준다. 호출자는
  `app/services/character/chat_svc.py:360`·`:365`·`:597`.
- 같은 커밋(`3b5b26d`, 2026-09-05)이 만든 `member_chapter_settlement`(alembic
  `055_member_chapter_settlement.py`, 모델 `app/models/member/member_chapter_settlement.py`)는
  회원·캐릭터·`chapter_uid`·`run_id`·`outcome` 을 행으로 갖는데, 커밋 본문이 이것을 "멱등키,
  부수적으로 PASS run id 를 남긴다"로 위치시켜 **정본이 아니라 부속물**로 취급한다.
- 두 번째 커밋 `91d9d9c`(같은 날 20:40)가 첫 커밋의 결함(정산 건수로 `stage + 1`)을 고치면서
  `gated_index` 를 추가해 UID→위치→정수→위치→UID 변환을 양방향으로 굳혔다. 같은 커밋 안에서
  조상 run 은 UID 원장(`last_passed_run_id`, `relationship.py:232`)으로 풀고 다음 챕터는 위치로
  푸는, 두 방식이 나눠 쓰인다.

**왜 부채인가.** 정수는 "무엇을 했는가"가 아니라 "편성에서 어디에 있는가"라서, 편성이 바뀌면
저장값의 의미가 같이 바뀐다.

- 라이브 캐릭터의 챕터 사이에 게이트 챕터를 끼워 넣으면 단계 2 회원이 다른 챕터에 도전 중인
  것으로 바뀐다(깬 챕터 재도전 또는 안 깬 챕터 건너뛰기).
- 게이트 챕터를 빼면 단계 3 회원이 게이트 개수 밖으로 나가 자유대화가 의도치 않게 열린다.
- 분기 편성(같은 위치에 챕터 둘)은 인덱스로 표현할 수 없다. ADR-0020 Reconsider When 의
  "분기 편성" 항목이 이것이다.
- chat-svc 는 ADR-0020 §5 로 "편성 배열의 위치를 읽지 않는다"를 기계적 가드로 걸어 위치 읽기를
  전부 지웠다(`67559d0`). 편성이 바뀌어도 chat-svc 는 영향이 없고, 시스템에서 가장 먼저 틀린
  답을 내는 곳이 이 함수 하나가 된다.
- chat-svc 는 정산에 `settlement.targetStage`·`relationship.stage`(STRANGER/ACQUAINTANCE/
  FLIRTING/DATING 문자열)를 실어 보내는데, `chat_svc.py:135-138` 은 그것을 **로그에만 찍고
  버린다**. 콘텐츠가 이미 말해 주는 사실을 위치로 다시 계산하는 셈이다.

**정석 모양(제안).** 정본은 회원×캐릭터별 **PASS 한 챕터 UID 집합**이고, 나머지는 파생이다.

| 파생값 | 계산 |
|---|---|
| 다음에 열 챕터 | 편성을 순서대로 보며 선행이 전부 집합에 있는 첫 미통과 챕터 |
| 자유대화 해금 | 게이트 챕터 UID 가 전부 집합에 있는가 |
| 조상 run (`carryoverFromRunId`) | 그 챕터의 최근 PASS run — 지금도 `last_passed_run_id` 가 이렇게 한다 |
| 표시용 `stage` | 집합의 챕터들이 가진 `targetStage` 최고값, 또는 개수. 뱃지·클립 세트·말투 밴드가 읽는다 |

새 테이블은 필요 없다. `member_chapter_settlement` 가 이미 그 집합이다(`outcome = 'PASS'` 행의
`chapter_uid`). 그 테이블을 정본으로 **읽기 시작**하고 `member_character.stage` 를 파생 캐시로
강등하면 된다.

**바꾸려면 걸리는 것.**

- `stage` 정수 소비자 9개 파일: `app/api/routes/characters.py:337`, `app/api/routes/clip_usage.py`
  (7곳), `app/api/routes/conversations.py:211`, `app/api/schemas/conversation.py:103`,
  `app/services/character/character_get.py`(5곳), `app/services/character/clip.py`(9곳),
  `app/services/character/media.py:32,156`. 전부 표시·선택용이라 파생값으로 대체 가능하다
  (ADR-0020 Decision Rationale 셋째 항목이 이미 그렇게 진단했다).
- 백필: 055 이전 정산은 `member_chapter_settlement` 에 행이 없어 `stage` 만 남아 있을 수 있다.
  초기 한 번만 "stage n 이면 게이트 1..n 을 PASS 로 간주"로 위치 변환을 하고, 이후에는 집합이
  정본이다. dev 회원 수가 적어 비용은 작다.
- 문서: ADR-0020 Decision §1 정본 표의 "관계 진행 정도(단계, 통과한 챕터, …)"를 "통과한 챕터
  UID 집합이 정본, 단계는 파생"으로 고친다. §7 의 판별자 서술은 그대로다.
- chat-svc 변경 없음. 지금 진행 중인 playthrough 은퇴(chat-svc 0004·0005)와 독립이라 api-svc
  단독으로 할 수 있다.

**지금 안 해도 되는 이유.** 현재 편성은 캐릭터마다 게이트 3개 선형 하나뿐이고, 그 조건에서는
위치와 UID 집합이 같은 답을 낸다. 편성을 바꾸거나 분기를 넣으려 할 때 **먼저** 처리해야 하는
선행 작업이다. ADR-0020 Reconsider When 이 그 조건을 이미 적어 두었다.

**출처.** 2026-09-06 chat-svc playthrough 이력 조사(제품·프로세스 관점)에서 도출. 도입 커밋
`3b5b26d`·`91d9d9c`(author YHK, co-author Claude Opus 5, 같은 세션).

## 검증 명령

```bash
# 위치 읽기 지점 — 이 세 함수가 사라지거나 파생값 계산으로 바뀌면 D1 완료
grep -n 'gated\[stage\]\|def gated_index\|def chapter_for_stage' app/services/character/chapter_catalog.py

# stage 정수 소비자 현황
grep -rn '\.stage\b' app --include='*.py' | grep -v test | grep -v 'entry_stage\|target_stage'

# 정본 후보 테이블의 PASS 행이 곧 진행 집합이다
grep -n 'chapter_uid\|outcome\|UniqueConstraint' app/models/member/member_chapter_settlement.py
```
