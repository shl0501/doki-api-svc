# `backend-deprecated` 중심 API 서버 통합 설계

- 작성일은 2026년 8월 30일입니다.
- 이 설계는 대화에서 승인된 통합 방향을 문서화한 것입니다.
- 최종 기준 저장소는 `sm-doki-labs/backend-deprecated`입니다.
- 기능 공급 저장소는 `sm-doki-labs/api-server`의 `dev` 브랜치입니다.
- 비교 기준 커밋은 `backend-deprecated@a74eaf3`와 `api-server@953a081`입니다.

## 1. 목표

`backend-deprecated`를 계속 배포되는 단일 `api-svc` 코드베이스로 유지하면서,
`api-server/dev`에만 있는 최신 기능을 선택적으로 이식한다. 통합이 끝나면 빌드, 테스트,
이미지 발행, DB 초기화, seed 적재, 배포가 모두 `backend-deprecated`만으로 가능해야 한다.
`api-server` 저장소는 통합 검증이 끝날 때까지 비교 자료로 보관하되, 배포 소스로 사용하지
않는다.

이 작업에서 “전부 보존한다”는 말은 다음 의미로 사용한다.

- `backend-deprecated`가 제공하는 기존 공개 API, 관리자 API, 내부 기능, 배포 기능을 제거하지
  않는다.
- `api-server/dev`에만 있는 사용자 기능과 운영 안정성 개선 사항을 빠뜨리지 않고 옮긴다.
- 같은 기능의 구현이 두 개라면 코드를 두 벌 유지하지 않고, 두 구현이 보장하던 동작을 하나의
  구현과 회귀 테스트로 통합한다.
- 테스트 배포 DB의 기존 행 데이터와 기존 마이그레이션 적용 상태는 보존 대상으로 삼지 않는다.
  통합 스키마를 새 DB에 적용한 뒤 기준 데이터를 다시 적재한다.

## 2. 확정된 결정

1. `backend-deprecated`를 기준 코드와 최종 Git 저장소로 사용한다.
2. `api-server/dev`를 기능 공급원으로 사용하며, 두 저장소의 관련 없는 Git 이력을 강제로
   병합하지 않는다.
3. 파일 전체를 덮어쓰지 않고 도메인과 계약 단위로 변경 사항을 이식한다.
4. 외부 서비스가 보는 이름은 계속 `api-svc`로 유지한다. ECR 저장소, ECS 서비스, 포트,
   헬스 체크, 공개 `/api/v1` 경로도 유지한다.
5. API DB는 초기화할 수 있으며, `backend-deprecated`의 Alembic 체인을 기준으로 신규 스키마를
   추가한다.
6. `chat-svc`, `voice-svc`, `streaming-gateway`의 DB와 코드베이스를 이번 병합에서 합치지 않는다.
   각 서비스의 소유권과 내부 계약만 검증한다.
7. 현재 배포는 테스트 환경이므로 무중단 전환, 이중 쓰기, 신·구 API 동시 운영은 구현하지
   않는다. 애플리케이션을 중단한 상태에서 DB를 재구성하고 전체를 다시 올린다.
8. 저장소 이름 변경은 통합 완료 후 별도 작업으로 다룬다. 이번 작업에서는 배포 연결점을
   불필요하게 바꾸지 않는다.

## 3. 검토한 통합 방법

### 3.1 선택한 방법: 기준 저장소에 기능을 선택적으로 이식한다

`backend-deprecated`의 현재 파일과 테스트를 유지한 상태에서 `api-server/dev`의 후속 기능을
도메인별로 옮긴다. 공통 파일은 의미 단위로 비교하고, 기준 저장소의 기존 기능과 공급 저장소의
신규 보장을 함께 만족하도록 수정한다.

이 방법은 현재 배포 소스와 CI/CD를 유지하고, 회원 탈퇴·푸시·관계 단계·통화 정산·관측 기능
같은 기준 저장소 전용 기능이 파일 덮어쓰기로 사라지는 것을 방지한다. 또한 공급 저장소의
opening 스트림과 UID 원장 같은 최신 기능을 독립적으로 검증할 수 있다.

### 3.2 사용하지 않는 방법: 관련 없는 Git 이력을 강제로 병합한다

두 저장소는 공통 커밋 이력이 없고, 같은 경로의 파일이 서로 다른 순서로 변경되었다. 이 방법은
대규모 텍스트 충돌을 만들지만 어떤 비즈니스 동작을 선택해야 하는지는 해결하지 못한다. 같은
번호의 Alembic revision이 서로 다른 내용을 갖는 문제도 자동으로 해결되지 않으므로 사용하지
않는다.

### 3.3 사용하지 않는 방법: `api-server/backend2`를 통째로 덮어쓴 뒤 레거시 기능을 복구한다

이 방법은 공급 저장소의 최신 스트리밍 코드를 빠르게 가져올 수 있지만, 기준 저장소 전용
라우트와 통화·관계 로직을 다시 찾아 복원해야 한다. 기존 CI와 프로덕션 Docker 실행 방식도
퇴행할 수 있다. 최종 기준 저장소가 `backend-deprecated`라는 결정과도 맞지 않으므로 사용하지
않는다.

## 4. 전체 서비스 구조와 소유권

```text
Web / iOS frontend
├── /api/v1/* ──> CloudFront / ALB ──> api-svc
│                                      (`backend-deprecated` 통합본)
│                                      └── 내부 HTTP/SSE ──> chat-svc
│                                                            └── 선택적 TTS ──> voice-svc
├── /gateway/* ─────────────────────────────────────────────> streaming-gateway
└── /voice/* ───────────────────────────────────────────────> voice-svc

streaming-gateway <── 실시간 전달 계약 ──> voice-svc

infra        : 네트워크, ECS, 서비스 디스커버리, ALB와 CloudFront를 소유한다.
deployments  : 배포할 소스 revision과 이미지 digest, 서비스별 배포 순서를 소유한다.
.env project : 환경별 서비스 설정과 비밀값의 전달 원본을 소유한다.
```

서비스별 책임은 다음과 같이 유지한다.

- 통합 `api-svc`는 회원 인증, 공개 API, 캐릭터 원장, 미디어, 팔로우, 갤러리, 쇼츠,
  크레딧, 플랫폼 대화 이력, 통화 오케스트레이션, `chat-svc` 스트림 중계를 소유한다.
- `chat-svc`는 캐릭터 대사 생성, 챕터 진행, 관계 판정, run, 생성 이벤트, `/finalize` 결과의
  정본을 소유한다.
- `voice-svc`는 TTS 생성과 음성 전달을 소유한다.
- `streaming-gateway`는 실시간 세션과 재생 대상 연결을 소유한다.
- 프런트엔드는 플랫폼 Bearer 인증과 공개 `/api/v1` 계약을 사용하며, 통화 시에는 gateway와
  voice API도 직접 사용한다.
- `backoffice`는 통합 `api-svc`의 관리자 캐릭터·미디어·챕터 동기화 계약을 사용한다.
- 각 서비스는 자체 DB를 계속 소유한다. 이번 작업은 서비스 간 DB를 합치거나 교차 DB
  외래키를 만들지 않는다.

## 5. 서비스 간 유지 계약

### 5.1 프런트엔드와 `api-svc`

기존 `/api/v1` 경로와 Bearer 인증 동작을 유지한다. 최소 보존 범위에는 인증, 회원 조회와
탈퇴, 푸시 토큰, 캐릭터, 탐색, 팔로우, 쇼츠, 갤러리, 좋아요, 대화, 크레딧, 통화 시작과 종료,
클립 관련 API가 포함된다. 기존 동기식 메시지 API는 스트리밍 API가 추가되어도 그대로
유지한다.

스트리밍 공개 계약은 다음과 같이 통합한다.

- `POST /api/v1/conversations/{characterRef}/messages:stream`은 일반 메시지를 전송하고
  `text/event-stream`을 반환한다.
- `POST /api/v1/conversations/{characterRef}/opening:stream`은 사용자가 먼저 말하지 않은
  세션 시작 대사를 전송한다.
- `GET /api/v1/conversations/{characterRef}/turns/{turnId}/events`는 숫자형
  `Last-Event-ID` 이후의 내구 이벤트를 재생한다.
- 성공한 스트림은 플랫폼이 만든 `X-Chat-Turn-Id`를 반환한다.
- `accepted`, `draft_delta`, `draft_reset`, `sentence`, `audio`, `video`, `output_ready`,
  `failed` 이벤트의 이름과 공개 payload 의미를 임의로 변경하지 않는다.
- 같은 회원의 같은 `client_message_id` 재시도는 같은 turn으로 수렴하며, 다른 메시지나
  캐릭터에 재사용하면 `409 CLIENT_MESSAGE_ID_REUSED`를 반환한다.

### 5.2 `api-svc`와 `chat-svc`

통합 API는 `CHAT_SVC_BASE_URL`과 내부 토큰 설정을 사용한다. 호출 시 플랫폼이
`X-User-Id`와 `X-RQC-Internal-Token`을 생성하며, 외부 요청에 포함된 동명 헤더를 신뢰하지
않는다. 스트림 요청은 `Accept: text/event-stream`을 사용한다.

`chat-svc`의 `202` 접수, `clientMessageId` 멱등성, run별 생성 잠금, 내구 이벤트 ID,
`Last-Event-ID`, `OPENING_WINDOW_CLOSED`, `GENERATION_IN_PROGRESS` 의미를 보존한다.
관계 진행과 챕터 성패는 `chat-svc`가 정본이며, 통합 API는 결과를 로컬
`member_character.stage`와 affinity에 반영한다. `chat-svc`를 사용하지 않는 캐릭터는 기존
로컬 관계 로직을 계속 사용한다.

### 5.3 음성과 gateway 계약

이번 코드 병합은 `voice-svc`와 `streaming-gateway`의 공개 계약을 변경하지 않는다.
통합 API가 스트림의 `tts_client_id`를 전달하는 동작과 프런트엔드가 gateway 및 voice API를
직접 사용하는 동작을 회귀 검사한다. 진행 중인 테스트 통화와 SSE 연결은 전체 재배포 시
종료될 수 있다.

## 6. 코드 통합 우선순위

### 6.1 `backend-deprecated` 구현을 유지하는 영역

다음 영역은 기준 저장소 구현을 유지하고 공급 저장소의 파일로 덮어쓰지 않는다.

- CI, Dockerfile, 로컬 compose, seed 실행 구조를 유지한다.
- 회원 탈퇴, 푸시 토큰, 클라이언트 trace, 개발 AI 로그, 클립 사용량, 관측 이벤트 기능을
  유지한다.
- `character.call_enabled`, `character_stage`, 단계별 스토리와 미디어, 통화 시작·종료,
  run 정산과 affinity 반영 기능을 유지한다.
- 기존 인증, 회원, 캐릭터, 탐색, 팔로우, 쇼츠, 갤러리, 좋아요, 크레딧 API를 유지한다.
- 로컬 LLM 대화 폴백, 로컬 TTS와 미디어·클립 선택 기능을 유지한다.
- 관리자 페이지와 기준 저장소에만 존재하는 디버그 도구를 기존 보안 조건과 함께 유지한다.

### 6.2 `api-server/dev`에서 이식하는 영역

기준 저장소에는 이미 `chat_character_id`, 초기 `chat_stream_turn`, `is_active`와 1차 운영용
SSE 구현이 들어와 있다. 이 부분을 처음부터 다시 복사하지 않고, 두 기준 커밋 사이에서 공급
저장소에만 추가된 다음 후속 동작과 테스트를 이식한다.

- `chat_stream_turn`에 generation attempt, worker/inline 실행 방식, 실패 코드와 재시도 가능
  여부를 기록하는 기능을 이식한다.
- 메시지와 opening을 `operation_kind`로 명시하여 재연결과 복구가 같은 상태 기계를 사용하도록
  만든다.
- 생성형 세션 opening 스트림, turn 0 검증, opening source 검증, 결정론적 opening 멱등 키,
  늦게 도착한 opening의 대화 이력 중복 방지 기능을 이식한다.
- 캐릭터와 챕터에 UUID 정체성을 발급하고, 캐릭터마다 챕터 슬롯 세 개를 유지하는 기능을
  이식한다.
- `chat-svc` 카탈로그의 캐릭터 UID와 챕터 UID를 검증하고, 활성화 및 재동기화를
  fail-closed 방식으로 처리하는 기능을 이식한다.
- 공개 캐릭터 응답과 관리자 응답에 UID 및 챕터 슬롯을 노출하고, 비활성 캐릭터가 공개 자산
  경로로 노출되지 않도록 하는 보강 사항을 이식한다.

### 6.3 공통 파일의 합성 규칙

공통 파일은 어느 한쪽을 통째로 선택하지 않고 다음 규칙으로 합성한다.

- `app/api/routes/conversation_stream.py`와 `app/services/chat_stream/*`에는
  `api-server/dev`의 후속 상태 기계와 opening 처리를 이식하되, `backend-deprecated`의 통화
  시작 시 run 정리, 종료 시 `/finalize`, 단계·affinity 정산 연결을 유지한다.
- `app/models/character/character.py`에는 기준 저장소의 `call_enabled`, `is_active`,
  `chat_character_id`와 모든 레거시 관계를 유지하면서 `character_uid`와 챕터 관계를 추가한다.
- `character_stage`는 앱에 표시할 관계 단계별 이야기와 미디어 구성을 소유한다.
  `character_chapter`는 `chat-svc` 카탈로그의 챕터 정체성과 동기화된 내용을 소유한다. 두
  테이블은 숫자 1~3을 사용하더라도 서로 대체하지 않는다.
- 위임 캐릭터의 `handle`과 `chat_character_id`는 같은 `chat-svc` 슬러그로 유지한다.
  `chat_character_id` 컬럼은 명시적 계약 필드로 남기지만, 코드 상수 매핑표나 별도의 fallback
  매핑 계층은 다시 만들지 않는다.
- `app/api/router.py`는 기준 저장소 라우터의 합집합을 유지하고 opening·챕터 관련 기능만
  추가한다. 기준 저장소 전용 라우터를 제거하지 않는다.
- `app/config.py`는 기준 저장소 설정 전체를 유지하고, 공급 저장소의 opening 및 stream 관련
  설정 중 누락된 키만 추가한다.
- 공급 저장소에 생성된 `__pycache__`, 로컬 계획 파일, 개발 전용 실행 부산물은 이식하지
  않는다.

## 7. 스키마와 기준 데이터

### 7.1 Alembic 기준선

`backend-deprecated`의 `001`부터 `035_character_handle_slug`까지를 유일한 기준 체인으로
유지한다. `api-server/dev`의 `028`부터 `035`까지를 같은 revision 이름으로 복사하지 않는다.
공급 저장소의 `028_chat_character_id`, `029_chat_stream_turn`, `030_character_active`에 대응하는
스키마는 기준 체인의 `032`부터 `034`에 이미 존재한다. 그 이후의 공급 저장소 스키마 변경만
다음 순서의 신규 revision으로 다시 작성한다.

1. `036_chat_stream_attempt`는 `generation_attempt`, `execution_mode`, `failure_code`,
   `failure_retryable`과 관련 제약조건 및 인덱스를 추가한다.
2. `037_chat_stream_operation`은 `operation_kind=message|opening`과 관련 제약조건 및 인덱스를
   추가한다.
3. `038_character_chapter`는 `character_chapter` 테이블과 캐릭터·번호·카탈로그 ID 관련
   제약조건을 추가한다.
4. `039_character_uid`는 `character.character_uid`,
   `character_chapter.chapter_uid`, 고유 제약조건과 캐릭터별 슬롯 세 개를 추가한다.

최종 체인은 `alembic heads` 결과가 하나여야 한다. 신규 migration은 schema와 제약조건을
소유하고, 제품 기준 데이터의 문구나 미디어 자산을 소유하지 않는다.

### 7.2 seed 정책

`api-server/dev`의 `031_pdf_five_character_ledger`가 수행하던 캐릭터 데이터 삽입과 변경은
Alembic에 복사하지 않고 `backend-deprecated`의 통합 seed 번들로 옮긴다. 통합 seed는 다음을
만족해야 한다.

- 다섯 기준 캐릭터의 canonical handle, `chat_character_id`, 고정 character UID와 챕터 UID를
  적재한다.
- 기준 저장소가 가진 음성, 미디어, 단계 이야기, 클립, 갤러리 등 기존 seed 자산을 보존한다.
- 캐릭터마다 챕터 슬롯 세 개를 만들고, 동일 seed를 다시 실행해도 중복 행을 만들지 않는다.
- seed 완료 후 캐릭터·챕터 UID가 `chat-svc` 카탈로그와 일치하는지 검증한다.

### 7.3 DB 재구성 범위

통합 배포에서는 `api-svc`가 사용하는 테스트 DB만 새로 만든다. `chat-svc` DB,
`voice-svc`의 저장소, gateway Redis, 오브젝트 스토리지는 이번 병합을 이유로 초기화하지
않는다. API DB 재구성 순서는 빈 DB 생성, `alembic upgrade head`, 통합 seed 적재, 무결성
검사 순서로 고정한다.

## 8. 배포와 환경 설정

### 8.1 이미지와 배포 소스

`backend-deprecated`의 현재 CI가 테스트 성공 후 ARM64 이미지를
`influencer/api-svc` ECR 저장소에 발행하고 `deployments`에 artifact 알림을 보내는 구조를
유지한다. `deployments/deployments/dev/api-svc.yaml`도 이미
`sm-doki-labs/backend-deprecated`를 가리키므로 저장소 전환은 필요하지 않다. 통합 후에는
revision과 digest만 새 커밋과 이미지로 갱신한다.

현재 Dockerfile처럼 API 시작과 Alembic 실행을 분리한다. 이미지에는 자동 migration
ENTRYPOINT를 추가하지 않으며, 프로덕션 기본 명령에 `--reload`를 사용하지 않는다.
`deployments/scripts/deploy.sh`가 같은 이미지로 `alembic upgrade head` 일회성 작업을 먼저
실행한 뒤 ECS 서비스를 갱신하는 계약을 유지한다.

### 8.2 `.env` 프로젝트

`.env`는 독립 Git 프로젝트이며 배포 설정의 원본으로 취급한다. 비밀값은 코드, 설계 문서,
로그, 배포 manifest에 복사하지 않는다. 배포 도구가 읽는
`<environment>/<service>/.env` 구조에 맞추어 최소한 `dev/api-svc/.env`를 제공하고, 기존
`backend/.env`의 API 설정을 그 계약에 맞게 이전한다.

통합 API 설정에는 기존 backend 키와 함께 chat-svc 내부 주소·토큰, stream 및 opening 기능
플래그, stream 용량과 복구 한도, OAuth, Postgres, JWT, CORS, 허용 호스트 설정이 포함되어야
한다. 값 자체가 아니라 필수 키의 존재 여부를 배포 전 검사한다. 파일이 없을 때 SSM 동기화를
조용히 건너뛰는 현재 동작은 배포 사전 검사에서 실패로 처리한다.

### 8.3 인프라 계약

통합 API는 포트 `8000`과 `/health`를 유지한다. CloudFront `/api/*`에서 ALB를 거쳐
`api-svc`로 들어오는 경로와 `chat.dev.internal:8010`, `voice.dev.internal:8787` 같은 내부
서비스 디스커버리 계약을 변경하지 않는다. Terraform의 리소스 이름에 남아 있는
`backend-deprecated` 표현은 이번 병합의 기능상 장애가 아니므로 대규모 이름 변경을 하지
않는다.

## 9. 통합 및 재배포 흐름

개발과 검증은 서비스 중단 전에 끝낸다. 실제 재배포는 다음 순서로 한 번 수행한다.

1. `backend-deprecated` 통합 브랜치에서 전체 단위 테스트, fresh DB migration 테스트,
   통합 테스트와 이미지 빌드를 통과시킨다.
2. `chat-svc` 카탈로그에서 다섯 캐릭터와 UID·챕터 계약을 검증한다.
3. 프런트엔드와 모든 애플리케이션의 신규 요청을 중단하고 테스트 작업을 내린다.
4. 기존 `api-svc` 테스트 DB를 폐기하고 빈 DB를 만든다.
5. 통합 이미지로 `alembic upgrade head`를 실행하고 통합 seed를 적재한다.
6. DB revision, 캐릭터 수, 캐릭터별 챕터 슬롯 세 개, UID 고유성, 주요 외래키를 검사한다.
7. 기반 DB와 캐시를 확인한 뒤 `streaming-gateway`, `voice-svc`, `chat-svc`, 통합
   `api-svc`, 프런트엔드 순서로 기동한다.
8. 각 서비스의 health 또는 readiness가 통과한 뒤 서비스 간 계약 smoke test를 실행한다.
9. 모든 검사가 통과하면 테스트 트래픽을 다시 허용한다.

## 10. 오류 처리와 롤백

- 코드 통합 중 공통 파일에서 동작 선택이 불명확하면 파일 전체를 선택하지 않고, 양쪽 테스트와
  호출자를 근거로 공개 계약을 먼저 고정한다.
- migration 또는 seed가 실패하면 API 서비스를 올리지 않는다. 빈 API DB를 다시 만들고
  원인을 수정한 뒤 처음부터 재실행한다.
- 통합 이미지가 기동하지 않으면 `deployments`에 기록된 직전 digest와
  `backend-deprecated@a74eaf3`를 사용해 이전 테스트 API를 다시 만들 수 있다.
- DB 행 보존은 요구사항이 아니므로 DB snapshot 복구를 롤백 전제에 넣지 않는다. 다만
  `chat-svc`와 다른 서비스의 저장소는 건드리지 않으므로 해당 서비스 데이터에는 롤백 작업이
  발생하지 않는다.
- opening 기능만 실패하면 `CHAT_OPENING_STREAM_ENABLED=false`로 신규 opening 접수를 끄되,
  일반 메시지 스트림과 기존 동기식 대화 API는 유지한다.
- stream 기능이 실패하면 `CHAT_STREAM_ENABLED=false`로 신규 stream 접수를 끄고 기존 동기식
  메시지 API로 진단할 수 있어야 한다.

## 11. 검증 전략

### 11.1 기능 보존 검사

두 기준 커밋의 HTTP method와 route path를 목록화하고 최종 라우터가 그 합집합을 제공하는지
검사한다. 완전히 같은 route는 한 구현만 남기며, 기준 저장소 전용 route와 공급 저장소 전용
opening·챕터 기능은 모두 최종 목록에 있어야 한다. route가 아닌 기능은 모델, 서비스,
설정 키, migration, seed, 테스트 목록으로 별도 비교한다.

### 11.2 백엔드 테스트

- 기존 `backend-deprecated` 테스트는 삭제하거나 무시하지 않고 모두 통과시킨다.
- `api-server/dev`의 UID, 챕터 동기화, 활성화, opening, stream attempt, operation-aware 복구
  테스트를 기준 저장소 구조에 맞게 이식하고 모두 통과시킨다.
- 통화 시작이 background run 정리를 호출하는지, 통화 종료가 `/finalize` 결과를 단계와
  affinity에 반영하는지 별도 회귀 테스트로 고정한다.
- 회원 탈퇴, 푸시 토큰, 단계 이야기, 클립 사용량, 관측 route가 최종 라우터에 남아 있는지
  검사한다.

### 11.3 DB 테스트

- 실제 PostgreSQL의 빈 DB에서 `alembic upgrade head`가 한 번에 성공해야 한다.
- upgrade 후 migration head가 `039_character_uid` 하나여야 한다.
- seed를 두 번 실행해도 캐릭터, voice, 챕터 슬롯과 관련 자산이 중복되지 않아야 한다.
- 모든 캐릭터 UID와 챕터 UID가 유효하고 고유해야 하며, 캐릭터마다 슬롯 1·2·3이 정확히 하나씩
  있어야 한다.

### 11.4 서비스 통합 테스트

- 플랫폼 인증으로 일반 메시지 stream을 열고 `accepted`부터 terminal event까지 중계되는지
  검사한다.
- 연결을 끊은 뒤 `Last-Event-ID`로 재연결하여 terminal persistence가 한 번만 발생하는지
  검사한다.
- opening stream이 turn 0과 허용된 source를 반환하고, 첫 일반 메시지와 대화 이력 순서가
  뒤집히지 않는지 검사한다.
- `chat-svc` 내부 헤더, `202` 접수, `clientMessageId`, `/finalize` 계약을 검사한다.
- 프런트엔드의 로그인, 캐릭터 탐색, 팔로우, 대화, 통화, 갤러리, 쇼츠, 좋아요와 회원 탈퇴
  smoke test를 실행한다.
- voice와 gateway를 연결한 테스트 통화에서 문장 전달과 세션 정리가 정상인지 검사한다.

### 11.5 배포 검사

- CI에서 전체 테스트가 성공한 커밋만 이미지로 발행해야 한다.
- 배포 manifest의 source repo는 계속 `sm-doki-labs/backend-deprecated`여야 한다.
- API migration 일회성 작업이 성공해야 ECS API 서비스가 갱신되어야 한다.
- 필수 `.env` 파일이나 키가 없으면 SSM 동기화 전에 배포가 실패해야 한다.
- 로그와 배포 출력에 내부 토큰, OAuth 비밀값, DB 비밀번호, `tts_client_id`가 노출되지 않아야
  한다.

## 12. 구현 단계의 경계

구현은 다음 경계를 따라 진행한다. 각 단계는 자체 테스트와 리뷰를 통과한 뒤 다음 단계로
넘어간다.

1. 두 기준 커밋의 기능·route·설정·migration 차이를 기계적으로 목록화하고 보존 표를 고정한다.
2. `036`부터 `039`까지의 스키마와 ORM 모델을 추가한다.
3. character UID, 챕터 슬롯, 카탈로그 동기화, 관리자·공개 API를 이식한다.
4. stream attempt 상태와 operation-aware ledger를 이식한다.
5. generated opening route와 복구·persistence 동작을 이식한다.
6. 기준 저장소의 통화 정산, 관계 단계, 레거시 route를 합성된 스트림·캐릭터 모델에 다시
   연결하고 회귀를 검사한다.
7. canonical seed와 fresh DB 검증을 완성한다.
8. `.env` 경로, 배포 사전 검사, manifest와 인프라 계약을 검증한다.
9. 전체 서비스 통합 테스트를 통과시킨 뒤 테스트 환경을 재구축한다.

## 13. 범위에서 제외하는 작업

- 테스트 DB의 기존 행 데이터를 변환하거나 보존하지 않는다.
- 두 저장소의 과거 Git commit graph를 하나로 합치지 않는다.
- `backend-deprecated` 저장소와 인프라 리소스의 이름을 이번 작업에서 변경하지 않는다.
- `chat-svc`, `voice-svc`, `streaming-gateway`, 프런트엔드를 통합 API 저장소 안으로 옮기지
  않는다.
- 수평 확장을 위한 분산 stream recovery lease나 신규 Redis, Kafka, Celery를 추가하지 않는다.
- 제품 기능과 무관한 전면 리팩터링이나 클라우드 인프라 재설계를 수행하지 않는다.

## 14. 완료 조건

다음 조건을 모두 만족하면 통합이 완료된 것으로 본다.

- `backend-deprecated` 하나만으로 통합 API를 개발, 테스트, migration, seed, 이미지 빌드,
  배포할 수 있어야 한다.
- `api-server/dev`의 opening, UID, 챕터, stream attempt 기능이 최종 API에서 동작해야 한다.
- `backend-deprecated`의 회원 탈퇴, 푸시, 관계 단계, 통화 정산, 미디어·클립, 관측 기능이
  그대로 동작해야 한다.
- 최종 공개 route가 두 기준 커밋의 의도된 합집합이며, 삭제된 기능이 없어야 한다.
- 빈 PostgreSQL에서 `039_character_uid`까지 migration하고 통합 seed를 두 번 적재해도
  무결성이 유지되어야 한다.
- 프런트엔드, `chat-svc`, `voice-svc`, `streaming-gateway`와의 핵심 계약 테스트가 모두
  통과해야 한다.
- 테스트 환경의 `api-svc`가 새 backend 이미지로 기동하고 전체 smoke test가 통과해야 한다.
