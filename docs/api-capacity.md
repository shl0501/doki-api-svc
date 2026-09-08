# API Capacity Runtime

API는 프로세스당 하나의 ASGI 이벤트 루프와 lifespan을 기준으로 용량을 공유한다. 여러 프로세스와 여러 서비스가 사용하는 실제 제공자 할당량은 배포 설정에서 합산해야 한다. 아래 값은 프로세스 내 동시성 기본값이며, 확인된 운영 RPM·TPM을 대신하지 않는다.

## Finite HTTP Lanes

| Environment | Default | Behavior |
|---|---:|---|
| `CHAT_REST_HTTP_MAX_CONNECTIONS` | 20 | 짧은 REST, 원본 조회, 정산이 함께 사용하는 연결 풀의 상한이다. |
| `CHAT_REST_SHORT_CONCURRENCY` | 8 | journey, session, 일반 REST와 opening UUID 해석이 공유한다. |
| `CHAT_HISTORY_LOOKUP_CONCURRENCY` | 8 | 서로 다른 이력·미리보기·복구 요청의 원본 조회가 공유한다. |
| `CHAT_FINALIZATION_HTTP_CONCURRENCY` | 4 | 정산의 원본 조회·run 조회·finalize·close가 사용하며 다른 요청은 쓸 수 없다. |
| `CHAT_REST_MAX_WAITERS` | 32 | 각 예약분에서 기다릴 수 있는 요청 수를 제한한다. |
| `CHAT_REST_WAIT_SECONDS` | 0.25 | 각 예약분의 입장 대기 시간을 제한한다. |
| `CALL_FINALIZATION_CONCURRENCY` | 2 | 프로세스에서 동시에 실행하는 정산 시도 수를 제한한다. |
| `CALL_FINALIZATION_MAX_OBSERVERS` | 128 | 정산 변경을 기다리는 HTTP 요청 수를 제한한다. |

세 HTTP 예약분의 합이 연결 풀보다 크거나 정산 실행 수가 정산 HTTP 예약분보다 크면 설정을 거절한다. SSE는 기존 전용 풀과 스트림 제한을 유지한다. 일반 전송은 기존 실패 반환 규칙을 유지하고, 원본을 읽지 못한 엄격한 이력 요청은 503을 반환한다. opening UUID 실패는 기존 자막 전용 폴백을 유지한다.

정산 작업자만 작업을 claim하고 실행한다. `/end`와 `ensure_run`은 lifespan 작업자를 깨우고 같은 run의 변경 알림을 공유한다. 다른 프로세스가 완료한 작업도 하나의 묶음 조회로 감지한다. lifespan 밖의 요청은 작업자를 임시로 만들지 않으며 미완료 상태를 반환한다. 관리용 단일 실행 `run_one_due`도 같은 프로세스 실행 제한을 거친다.

HTTP 취소는 관찰만 해제한다. 이미 시작한 짧은 DB 연산과 세션 정리는 끝까지 기다린 뒤 취소를 전달하여 커서나 checkout 정리 작업을 남기지 않는다. 프로세스 종료로 시도가 취소되면 기존 lease가 만료된 뒤 복구한다. 각 시도의 시간 제한은 모든 원본 조회를 직렬로 수행하는 최악의 경우와 HTTP 입장 대기 및 원격 호출을 합산하며, lease에는 추가로 30초를 확보한다. 영속 재시도 횟수에는 상한을 추가하지 않는다. 기본값에서 시도 제한은 249.75초, lease는 279.75초다. 기존 lease 189초보다 길며, 공유 예약분의 경합을 고려해 모든 조회를 직렬로 계산한 의도적인 여유다. 근거 없이 다시 줄이지 않는다.

## Provider Admission

| Environment | Default | Behavior |
|---|---:|---|
| `API_PROVIDER_CAPACITY_MODE` | shadow | RPM·TPM의 `off`, `shadow`, `enforce`를 선택하며 동시성 제한은 항상 적용한다. |
| `API_PROVIDER_MAX_CONCURRENT` | 4 | 분류·planner와 클립 선택의 실제 SDK 호출이 공유한다. |
| `API_PROVIDER_MAX_WAITERS` | 16 | SDK 호출 전 기다리는 요청 수를 제한한다. |
| `API_PROVIDER_WAIT_SECONDS` | 0.25 | 동시성 입장 및 제공자 용량 대기를 각각 제한한다. |
| `API_PROVIDER_RPM` | 미설정 | 확인된 프로세스 할당량을 설정하며 시작 간격을 일정하게 유지한다. |
| `API_PROVIDER_TPM` | 미설정 | 최근 60초 동안 예약한 입력·출력 토큰의 합을 제한한다. |
| `API_PROVIDER_OUTPUT_TOKEN_RESERVE` | 미설정 | 강제 적용 시 명시적인 출력 상한을 설정한다. |

API의 해당 호출 경로 전체가 하나의 보수적인 할당량을 공유하므로 동일 키를 쓰는 분류와 클립 선택이 서로의 제한을 우회하지 않는다. 키나 모델별로 별도 풀을 만들어 할당량을 늘리지 않는다. 여러 제공자 계정을 사용하는 배포도 각 계정에 대해 이 API 할당량과 다른 서비스의 할당량을 검증해야 한다. TTS와 기존 로컬 응답 생성은 이 변경 범위에 포함하지 않는다.

`enforce`는 RPM, TPM, 출력 상한 세 값이 모두 있어야 시작할 수 있다. 이 모드만 `max_completion_tokens`를 명시적으로 전달한다. 프롬프트·모델은 바꾸지 않는다. 입력은 UTF-8 바이트와 structured schema 및 메시지 framing 여유분으로 보수적으로 예약하고, 출력은 설정된 상한을 예약한다. 실제 사용량이 작아도 60초 이내에는 예약량을 환불하지 않는다. SDK 자동 재시도는 이 경로에서 0이며, 실패·초과는 기존 클립/분류 폴백으로 처리한다. DB 맥락과 후보는 외부 호출 전에 모두 읽고 트랜잭션을 끝낸다.

`shadow`는 용량 초과 예상 여부를 기록하며 RPM·TPM으로 호출을 거절하지 않는다. 출력 상한이 없을 때의 shadow 토큰 계량은 입력만 반영하므로 운영 TPM 안전성의 증거로 사용할 수 없다. 확인되지 않은 제공자 한도를 기본값으로 넣지 않는다.

## Consumer Contract

`ASSESSMENT_CAPACITY_EXCEEDED`는 HTTP 503, `retryable=true`, 1초 이상의 `Retry-After`로 전달한다. SSE POST의 upstream 거절은 스트림을 열지 않고 같은 HTTP 오류를 반환하며 스트림 예약분을 해제한다. `409 ASSESSMENT_BACKLOG`는 계속 호환된다. 공용 예제는 `tests/fixtures/contracts/assessment-capacity-exceeded.json`에 보관한다.

`/calls/{id}/end`의 200은 계속 완료된 정산 결과만 의미한다. 원격 용량 부족이나 지연이 발생해도 수락한 종료 의도와 정확한 run 신원을 유지하고 재시도한다. 미완료 상태를 200이나 202로 바꾸지 않는다.

## Verification And Rollout

가짜 제공자로 독립 이력 요청의 공유 상한, 정산 예약분, 큐 초과와 취소, 실제 DB checkout 반환, SDK create/parse의 공유 제한, 정산 작업자와 HTTP 관찰자의 혼합 동시성, 프로세스 종료 후 lease 복구를 확인한다. 유료 실모델 호출은 검증에 사용하지 않는다.

운영 강제 적용 전에 제공자·키·할당량 그룹별 총 RPM·TPM과 프로세스 수를 확인하고 Chat과 API 할당량을 합산한다. 확인되지 않은 값이 있으면 shadow를 유지한다. 이후 공개 오류 fixture와 실제 iOS의 재시도 동작을 확인한다. 스키마나 원장 형식은 바뀌지 않으므로 이 변경에 새로운 migration은 없다.
