# `backend-deprecated` 중심 API 서버 경량 통합 설계

- 작성일은 2026년 8월 30일입니다.
- 이 문서는 과도했던 최초 계획을 현재의 비운영 테스트 배포 조건에 맞게 축소한 승인본입니다.
- 최종 기준 저장소는 `sm-doki-labs/backend-deprecated`입니다.
- 기능 공급원은 `sm-doki-labs/api-server`의 `dev` 브랜치입니다.
- 비교 기준은 `backend-deprecated@a74eaf3`와 `api-server@953a081`입니다.

## 1. 목표

`api-server/dev`에만 있는 opening, character UID, chapter UID와 chapter catalog 기능을
`backend-deprecated`에 이식하여 하나의 `api-svc` 코드베이스로 만든다. 기존 테스트 배포와
API DB는 보존하지 않고, 통합본을 빈 API DB에 마이그레이션하고 기준 데이터를 다시 넣은 뒤
전체 서비스를 다시 올린다.

“두 프로젝트를 합친다”는 목표는 다음 세 조건을 동시에 만족할 때 달성된다.

1. `backend-deprecated`에만 있는 공개·관리 API, 통화, 관계 단계, 푸시, 미디어와 로컬 대화
   기능이 제거되지 않는다.
2. `api-server/dev`의 사용자 기능인 opening 스트림, 캐릭터·챕터 UID, 3개 chapter slot,
   catalog 동기화와 공개·관리 응답이 통합본에서 동작한다.
3. 빌드, 빈 DB 생성, seed와 배포가 `backend-deprecated`만으로 가능하고 `api-server`는 더
   이상 배포 소스로 사용되지 않는다.

## 2. 확정된 제약

- 최종 Git 이력과 코드 구조는 `backend-deprecated`를 따른다. 관련 없는 두 저장소의 Git
  이력을 강제로 병합하지 않는다.
- 같은 경로의 파일을 통째로 덮어쓰지 않고, 공급 기능을 기존 코드에 의미 단위로 합성한다.
- API DB의 기존 행과 마이그레이션 상태는 보존하지 않는다. `chat-svc`, `voice-svc`와
  `streaming-gateway`의 DB는 초기화하지 않는다.
- 외부 서비스 이름, ECR 저장소, ECS 서비스, 포트, 헬스 체크와 `/api/v1` 경로는 유지한다.
- 현재 배포는 운영 중이 아니므로 무중단 전환, 이중 쓰기, 데이터 변환 배치와 구·신 버전
  동시 운영을 구현하지 않는다.
- 기능 통합에 직접 필요하지 않은 운영 강화는 후속 작업으로 미룬다.

## 3. 선택한 통합 방식

`backend-deprecated`를 생존 코드로 두고 `api-server/dev`의 기능을 도메인별로 이식한다.
완료된 메시지 스트림 기반 작업은 유지하며, 아직 시작하지 않은 작업은 다섯 결과물로 합친다.

1. 메시지 스트림 기반을 검토하고 operation-aware opening 스트림을 한 번에 완성한다.
2. character UID, chapter UID, chapter slot, catalog 동기화와 API를 한 번에 완성한다.
3. 일곱 캐릭터와 스물한 chapter slot을 하나의 seed로 만들고 빈 DB에서 검증한다.
4. 런타임 설정과 배포 연결점만 최소한으로 수정한다.
5. 테스트 배포를 내리고 API DB만 재구성한 뒤 핵심 경로를 확인한다.

`api-server`를 통째로 복사하는 방식은 기존 통화·finalize·stage·푸시 기능을 덮을 위험이
크므로 사용하지 않는다. 최초 15단계 계획의 AWS 모의 환경, 세밀한 downgrade, 무중단 및
대규모 수동 점검은 현재 목표에 비해 비용이 커서 사용하지 않는다.

## 4. 서비스 경계

```text
frontend / backoffice
        │  /api/v1/*
        ▼
api-svc = backend-deprecated 통합본
        ├── 인증, 캐릭터 원장, UID, chapter 사본, 기존 제품 API
        ├── message/opening SSE 중계와 통화 오케스트레이션
        └── 내부 HTTP/SSE ──> chat-svc
                                  └── 선택적 TTS ──> voice-svc

frontend ──> streaming-gateway / voice-svc의 기존 직접 경로는 유지한다.
infra는 ECS·네트워크·주소·관리형 secret을 계속 소유한다.
deployments는 이미지와 배포 순서를 계속 소유한다.
.env 프로젝트는 환경별 파일 소유 설정을 계속 소유한다.
```

`chat-svc`는 대사 생성, run, chapter 진행과 finalize 결과의 정본이다. 통합 API는 사용자
인증, 로컬 원장, 공개 계약, SSE relay와 통화 정산 연결을 소유한다. 서비스 간 DB 외래키나
직접 DB 접근은 추가하지 않는다.

## 5. 현재까지 유지할 구현

통합 브랜치에는 다음 기반이 이미 구현되어 있으며 다시 만들거나 되돌리지 않는다.

- 기존 API surface를 고정하는 회귀 테스트가 있다.
- `036_chat_stream_attempt`가 generation attempt, 실행 방식, 실패 코드와 retry 가능 여부를
  저장한다.
- 메시지 SSE는 accepted 선저장, attempt 검증, 안전한 오류 정규화, terminal exactly-once와
  worker recovery를 사용한다.

이 기반은 opening과 message가 같은 상태 기계를 안전하게 공유하기 위한 직접 의존성이다.
다만 Alembic 테스트가 기존 logger를 끄는 문제는 기본 전체 테스트 순서를 신뢰할 수 있도록
최소 한 줄 설정과 회귀 테스트로 바로잡고, 현재 구현은 독립 검토를 한 번 더 받는다.

## 6. opening 스트림

### 6.1 DB와 원장

새 migration `037_chat_stream_operation`은 `chat_stream_turn.operation_kind`를 추가한다.
허용값은 `message`와 `opening`뿐이며 기존 행과 일반 메시지의 기본값은 `message`다. 같은
회원의 같은 `client_message_id`가 다른 operation에 사용되면 `409
CLIENT_MESSAGE_ID_REUSED`로 끝난다.

### 6.2 공개 계약

- `POST /api/v1/conversations/{characterRef}/messages:stream`은 기존 message 계약을 유지한다.
- `POST /api/v1/conversations/{characterRef}/opening:stream`은 선택적 `ttsClientId`만 받고
  사용자 메시지나 외부 client message ID를 받지 않는다.
- opening의 client message ID는 run ID에서 결정론적으로 생성한다.
- message는 양수 `turnNo`, opening은 `turnNo == 0`만 허용한다.
- opening의 terminal `source`는 `generated`, `fallback`, `pinned`만 허용한다.
- opening은 캐릭터 발화만 history에 기록하며, 이미 message가 완료된 run에 늦게 도착하면
  중복 history를 만들지 않는다.
- message와 opening은 capacity, accepted-before-response, reconnect와 내구 이벤트 replay를
  공유한다. message만 기존 finalize hook을 실행한다.

`CHAT_OPENING_STREAM_ENABLED`은 신규 opening 요청만 막는다. 이미 소유한 turn의 replay와
recovery는 설정이 꺼져도 계속 가능해야 한다.

## 7. 캐릭터와 chapter 원장

### 7.1 단일 최종 migration

새 migration `038_character_catalog`은 최초 계획의 중간 `038`과 `039`를 하나로 합친다.
최종 head는 `038_character_catalog`이다.

- `character.character_uid`는 non-null unique UUID다.
- `character_chapter`는 `chapter_uid`, `character_id`, `number`, chat catalog 사본 필드와
  동기화 시각을 가진다.
- `chapter_uid`는 non-null unique UUID다.
- 캐릭터 안의 `number`와 non-null `chat_chapter_id`는 각각 중복될 수 없다.
- `number >= 1`이고 `turn_limit`은 비어 있거나 1 이상이어야 한다.
- catalog 동기화 전 slot의 content 필드는 비어 있을 수 있다.
- 캐릭터 생성은 character UID 하나와 1·2·3번 chapter slot UID 세 개를 발급한다.

API DB는 빈 상태에서 재구성하므로 과거 행을 보존하는 중간 모델과 복잡한 downgrade 데이터
복구는 만들지 않는다. migration은 빈 DB에서 `035 -> 036 -> 037 -> 038` 선형 체인과 최종
스키마를 증명하면 된다.

### 7.2 catalog 동기화와 API

`chat-svc` catalog 응답은 다음 조건을 모두 만족해야 적용한다.

- character UID가 로컬 원장과 같다.
- chapter가 정확히 1·2·3번이며 각 chapter UID가 해당 slot과 같다.
- entry stage, chapter ID, 제목, 목표와 turn limit가 유효하다.

검증 실패 시 활성화와 재동기화는 한 transaction 전체를 롤백한다. 성공 시 기존 slot의 PK와
UID는 바꾸지 않고 content 사본만 갱신한다.

관리 API는 character UID와 chapter slot을 응답하고 활성화·재동기화 경로에서 같은 검증
서비스를 사용한다. 공개 chapter API는 활성 캐릭터의 동기화된 slot과 chapter UID를
제공한다. 기존 공개 character 응답 형태, 비활성 캐릭터 필터와 기존 모든 제품 필드는
유지한다.

## 8. 기준 데이터

통합 seed는 기존 `backend-deprecated`의 미디어, stage, story, clip, gallery와 shorts 데이터를
유지하면서 다음 원장 데이터를 추가한다.

- 캐릭터는 총 7개다.
- 각 캐릭터는 고정 character UID 하나와 고정 chapter UID 세 개를 가진다.
- chapter slot은 총 21개이며 seed 직후 content는 비어 있을 수 있다.
- `api-server/dev`의 정본 다섯 캐릭터와 열다섯 chapter UID는 바이트 단위로 동일하다.
- 나머지 두 캐릭터도 저장소에 고정된 UUID를 사용하여 재적재 때 identity가 바뀌지 않는다.

`python -m scripts.seed load`는 같은 빈 DB 기반에서 두 번 실행해도 행 수와 PK·UID 집합을
바꾸지 않아야 한다. 실제 PostgreSQL 임시 DB에 migration head를 적용한 뒤 두 번 적재하는
테스트를 release gate로 유지한다.

## 9. 최소 런타임과 배포 변경

### 9.1 백엔드 저장소

`.env.example`과 README에는 message/opening flag, migration head, seed 순서와 서비스 소유권만
정리한다. Docker image가 Alembic, scripts와 seed bundle을 포함하는지는 한 개의 artifact
계약 테스트로 확인한다. 현재 이미지 발행 gate와 production command는 유지한다.

### 9.2 `.env` 프로젝트

현재 `backend/.env`는 배포 코드가 찾는 위치가 아니다. 파일을 `dev/api-svc/.env`로 옮기고
message/opening 설정을 추가한다. Terraform이 이미 소유하는 `POSTGRES_PASSWORD`,
`CHAT_SVC_BASE_URL`, `CHAT_SVC_INTERNAL_TOKEN`은 파일에서 제거하여 중복 주입을 막는다.
값은 로그, diff나 검증 출력에 노출하지 않는다.

### 9.3 deployments 프로젝트

현재 API 배포는 migration 성공 뒤 서비스를 갱신한다. 그 사이에 다음 한 단계만 추가한다.

```text
task definition 등록 -> alembic upgrade head -> python -m scripts.seed load -> service update
```

가짜 AWS 응답을 만드는 광범위한 fail-closed framework는 이번 범위에서 제외한다. 실제 env
경로 존재 여부와 shell 문법을 확인하고, API 배포 함수의 외부 호출만 작은 test double로
바꿔 migration → seed → service update의 관찰 가능한 실행 순서를 검증한다.

## 10. 콜드 재배포

기능·설정·배포 코드가 각각 검토되고 병합된 뒤 다음 순서로 한 번에 다시 올린다.

1. 현재 dev 서비스를 중단한다.
2. API DB만 삭제하고 새로 만든다.
3. 통합 API image에서 `alembic upgrade head`를 실행한다.
4. 같은 image에서 `python -m scripts.seed load`를 실행한다.
5. `chat-svc`, `voice-svc`, `streaming-gateway` 같은 의존 서비스를 먼저 확인하고 API와
   frontend를 올린다.
6. 핵심 smoke가 통과하면 `api-server`를 dev 배포 소스에서 제거된 것으로 간주한다.

실제 서비스 중단, DB 삭제, 원격 merge·push와 image 발행은 파괴적 또는 외부 상태 변경이므로
실행 직전에 대상과 명령을 다시 제시하고 사용자의 승인을 받는다.

## 11. 검증 범위

### 11.1 자동 검증

- 기존 API surface 회귀 테스트가 통과해야 한다.
- message와 opening의 admission, SSE, persistence, recovery 핵심 테스트가 통과해야 한다.
- character/chapter migration, UID 발급, catalog sync와 공개·관리 API 테스트가 통과해야 한다.
- 빈 PostgreSQL에서 migration과 seed 두 번 적재가 통과해야 한다.
- 기본 순서의 전체 backend test suite가 통과해야 한다.
- Alembic head가 정확히 `038_character_catalog` 하나여야 한다.
- 배포 shell 문법과 migration → seed → service update 순서를 확인해야 한다.

### 11.2 배포 후 핵심 smoke

- API와 각 의존 서비스 health가 정상이어야 한다.
- guest 인증이 성공해야 한다.
- seed 원장의 character UID와 공개 chapter 응답의 chapter UID가 고정값과 같아야 한다.
- opening SSE가 accepted부터 terminal까지 도달해야 한다.
- message SSE와 turn event replay가 동작해야 한다.
- 기존 동기식 대화 또는 통화 경로 하나가 동작하여 생존 저장소 기능 보존을 확인해야 한다.

## 12. 이번 범위에서 제외하는 작업

- 운영 DB 행 이관, 무중단 전환, 이중 쓰기와 traffic canary는 제외한다.
- 모든 migration의 세밀한 downgrade와 중간 ORM 상태 테스트는 제외한다.
- 가짜 AWS 기반 env 검증 framework와 feature-flag rollback 훈련은 제외한다.
- 모든 좋아요·푸시·미디어·삭제 흐름의 수동 UI 점검은 제외한다.
- 전체 서비스의 문서 재편과 저장소 이름 변경은 제외한다.
- 성능 튜닝, 추가 관측 지표와 일반화된 배포 hardening은 후속 backlog로 남긴다.

## 13. 완료 조건

다음 조건을 모두 충족하면 두 프로젝트의 통합이 완료된 것으로 본다.

1. `backend-deprecated`의 전체 테스트가 기본 순서로 통과한다.
2. 최종 migration head가 `038_character_catalog`이며 빈 API DB가 migration과 seed로
   재현된다.
3. opening, chapter와 UID 기능이 통합 API에서 동작한다.
4. 기존 API surface와 대표 통화 또는 동기식 대화 경로가 유지된다.
5. `.env`와 `deployments`의 최소 연결 변경이 적용된다.
6. 콜드 재배포 후 핵심 smoke가 통과한다.
7. dev 배포 source가 `backend-deprecated` 하나로 수렴한다.
