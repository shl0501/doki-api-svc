# API Capacity Runtime

API는 프로세스당 하나의 ASGI 이벤트 루프와 lifespan을 기준으로 용량을 공유한다. 여러 프로세스와 여러 서비스가 사용하는 실제 제공자 할당량은 배포 설정에서 합산해야 한다. 아래 값은 프로세스 내 동시성 기본값이며, 확인된 운영 RPM·TPM을 대신하지 않는다.

## Finite HTTP Lanes

| Environment | Default | Behavior |
|---|---:|---|
| `CHAT_REST_HTTP_MAX_CONNECTIONS` | 20 | 짧은 REST, 원본 조회, 정산이 함께 사용하는 연결 풀의 상한이다. |
| `CHAT_REST_SHORT_CONCURRENCY` | 8 | journey, session, 일반 REST, opening UUID 해석과 통화 음성 replay 조회가 공유한다. |
| `CHAT_HISTORY_LOOKUP_CONCURRENCY` | 8 | 서로 다른 이력·미리보기·복구 요청의 원본 조회가 공유한다. |
| `CHAT_FINALIZATION_HTTP_CONCURRENCY` | 4 | 정산의 원본 조회·run 조회·finalize·close가 사용하며 다른 요청은 쓸 수 없다. |
| `CHAT_REST_MAX_WAITERS` | 32 | 각 예약분에서 기다릴 수 있는 요청 수를 제한한다. |
| `CHAT_REST_WAIT_SECONDS` | 0.25 | 각 예약분의 입장 대기 시간을 제한한다. |
| `CALL_FINALIZATION_CONCURRENCY` | 2 | 기존 정산 시도와 Chat lifecycle 완료 반영이 공유하는 프로세스 실행 상한이다. 완료 수신자 수도 이 값으로 고정한다. |
| `DB_BACKGROUND_MAX_CONNECTIONS` | 4 | 같은 pool 안에서 고정 배경 작업이 동시에 점유할 수 있는 DB 연결 수다. 나머지는 요청 몫이다. 측정으로 증명된 최적값이 아니라 최초 배치 정책이다. |
| `CALL_FINALIZATION_MAX_OBSERVERS` | 128 | 정산 변경을 기다리는 HTTP 요청 수를 제한한다. |
| `CHAT_HISTORY_BATCH_ENABLED` | false | 메시지 페이지의 정본 hydration을 Chat batch endpoint로 전환한다. true일 때 point fallback은 없다. |
| `CHAT_LIFECYCLE_COMMANDS_ENABLED` | false | 승인한 lifecycle 실행을 Chat의 영속 명령으로 전환한다. 공개 `/end` 계약은 바꾸지 않는다. |
| `CHAT_STREAM_MAX_CONCURRENT_STREAMS` | 100 | 준비 요청과 열린 stream이 함께 사용하는 프로세스 요청 소유권 총량이다. |
| `CHAT_STREAM_MAX_UNFINISHED_PER_PAIR` | 64 | 회원·캐릭터별 `pending`·`streaming` 참조의 영속 상한이다. |

통화 음성 replay(`app/services/conversation_voice/voice_assets.py::VoiceDeliveryClient`)는 voice-svc 배달 목록 조회와 자산 본문 읽기 각각에 짧은 예약분 permit 하나를 사용하며, opening UUID 해석과 같은 `CHAT_REST_SHORT_CONCURRENCY` 예약분과 `CHAT_REST_HTTP_MAX_CONNECTIONS` 연결 풀, 같은 `rest_client` 를 공유한다. `voice_asset_timeout_seconds` 기본값 10초는 opening 해석의 1.5초보다 훨씬 길므로 replay 가 몰리면 opening 해석의 입장 대기가 늘어난다. 자산 본문은 `voice_asset_max_bytes` 16 MiB 상한 안에서 버퍼로 받아 permit 을 오래 잡는 응답 본문을 만들지 않는다. 상한을 넘거나 전송이 실패하면 자막 폴백으로 강등하지 않고 재시도 가능한 503을 반환한다. 이 값들은 측정으로 검증한 처리량이 아니다.

세 HTTP 예약분의 합이 연결 풀보다 크거나 정산 실행 수가 정산 HTTP 예약분보다 크면 설정을 거절한다. SSE는 기존 전용 풀과 스트림 제한을 유지한다. 일반 전송은 기존 실패 반환 규칙을 유지하고, 원본을 읽지 못한 엄격한 이력 요청은 503을 반환한다. opening UUID 실패는 기존 자막 전용 폴백을 유지한다.

message와 opening POST는 먼저 총 요청 소유권 하나를 얻는다. run 연결이 필요한 요청만 준비 상한을 사용하며, 이미 연결된 turn과 call은 이 단계 상한을 쓰지 않는다. 준비가 끝나면 같은 controller 잠금에서 준비 소유권을 stream 소유권으로 전환한다. 전환 과정에서 두 번째 총 소유권이나 별도 대기열을 만들지 않는다. 정상 종료·오류·client disconnect·취소는 현재 단계의 소유권을 한 번만 반환한다.

유한 HTTP lane, lifecycle observer, history reconciliation·hydration, stream 준비·전환은 목적·활성 수·대기 수·대기 또는 실행 시간·결과·제한된 원인 코드를 bounded process-local event로 기록한다. 이벤트에는 call ID, 회원 ID, run ID, 사용자 본문을 넣지 않는다. 이 값은 작업 간 간섭을 진단하기 위한 것이며 영속 작업의 정본이나 replica 전체 합계가 아니다.

## Canonical History Batch

`CHAT_HISTORY_BATCH_ENABLED=true`이면 `list_messages`가 DB에서 논리 시각과 ID 커서로 확정한 페이지만 최대 20개 참조씩 `POST /v1/generation-results:batchGet`으로 조회한다. 최대 100개 서로 다른 참조는 순차 요청 5회가 상한이며 lookahead 행은 조회하지 않는다. 선행 reconciliation, 대화 목록 preview, 종료 확인은 기존 point read를 유지하므로 그 비용은 batch hydration과 별도로 계측한다.

요청 참조는 run, client message, generation job, attempt, terminal event, execution mode의 여섯 값을 모두 포함한다. API는 응답의 개수·순서·여섯 값·READY와 `output_ready` terminal·사용자 입력 fingerprint·segment index를 다시 검증한다. 한 항목이라도 누락되거나 바뀌면 페이지 전체를 기존 `503 CHAT_HISTORY_UNAVAILABLE` 계열로 반환한다. 성공한 앞 chunk만 반환하거나 point endpoint로 자동 전환하지 않는다.

transport는 explicit history lane을 사용한다. 각 응답은 `httpx`의 decoded byte iterator에서 1 MiB를 넘기기 전에 중단하고 그 뒤에만 JSON을 해석한다. 각 결과는 compact UTF-8 기준 48 KiB를 다시 확인한다. 전체 hydration deadline은 5초이며 각 chunk timeout은 남은 시간과 3초 중 작은 값이다. DB 페이지 transaction은 원격 hydration 전에 끝나고, 검증한 원문은 detached response DTO에만 옮기며 ORM이나 프로세스 공유 cache에 저장하지 않는다.

flag 기본값은 false다. Chat endpoint 배포와 과거 결과 크기 조사를 먼저 마친 뒤 켠다. true에서 404·409·413·422·503·timeout·잘못된 JSON은 모두 strict history unavailable로 처리한다. rollback은 flag를 명시적으로 false로 되돌려 기존 point hydration을 선택한다.

정산 작업자만 기존 정산 작업을 claim하고 실행한다. `/end`와 `ensure_run`은 lifespan 작업자를 깨우고 같은 run의 변경 알림을 공유한다. 다른 프로세스가 완료한 작업도 하나의 묶음 조회로 감지한다. lifespan 밖의 요청은 작업자를 임시로 만들지 않으며 미완료 상태를 반환한다. 관리용 단일 실행 `run_one_due`도 같은 프로세스 실행 제한을 거친다.

관찰자 상한 때문에 세션 연결이나 이전 통화의 정산 완료를 기다릴 수 없으면, 제한된 DB 조회로 현재 상태를 한 번 더 확인한다. 그 사이 세션 연결이나 종료가 확정됐으면 해당 결과를 보존하고, 여전히 기다려야 하면 `503 CHAT_STREAM_CAPACITY_EXCEEDED`, `retryable=true`, `Retry-After: 1`을 반환한다. 이를 run 부재로 취급해 502로 바꾸지 않는다. 프로세스의 SSE 상한으로 거절한 message·opening·events 요청도 같은 재시도 메타데이터를 반환한다.

`/end`의 관찰자 거절은 마지막 상태 조회 후에도 종료가 미완료일 때 기존 `503 CHAT_SETTLEMENT_UNAVAILABLE`에 `retryable=true`와 `Retry-After: 1`을 포함한다. HTTP 관찰을 거절해도 이미 저장된 세션 요청·멱등 키·종료 의도·claim은 유지하며, 기존 작업자가 계속 처리한다. 완료 뒤 같은 종료 요청을 반복하면 200을 반환하고 정산이나 `call_end` 이력은 중복 반영하지 않는다.

## Chat-Owned Lifecycle Completion

`CHAT_LIFECYCLE_COMMANDS_ENABLED=true`이면 API는 승인한 `FINALIZE` 또는 `CLOSE_WITHOUT_SETTLEMENT` 명령을 먼저 영속화하고 Chat에 전달한다. Chat의 202 접수는 완료가 아니며 공개 `/end`의 200 의미도 바뀌지 않는다. API는 작은 lifecycle status 응답으로 Chat이 소유한 run 상태와 완료된 settlement 신호를 읽어 명령 정책을 결정하고, Chat이 저장한 명령 결과는 별도 completion claim 계약으로 받는다. 검증된 finite `ABANDONED`의 `CLOSE_WITHOUT_SETTLEMENT` 완료만 판정 없는 종료의 정본 근거가 될 수 있다. 단순 API close 의도나 구버전의 미검증 상태는 이 경로를 열지 않는다.

lifespan은 `CALL_FINALIZATION_CONCURRENCY`와 같은 수의 완료 수신자를 고정해서 시작하며, 각 수신자는 한 번에 결과 하나만 claim한다. 후보 선택과 lease 갱신은 `FOR UPDATE SKIP LOCKED`를 쓰는 하나의 짧은 트랜잭션이다. 같은 due run을 여러 수신자가 동시에 고르지 않으며, 다른 run은 서로를 기다리지 않는다. 선택 순서는 `available_at, run_id`이고 한 번에 최대 20건이지만, 로컬 수신자는 즉시 처리할 수 있는 만큼만(기본 1건) claim해서 뒤에 남은 lease가 만료되지 않게 한다. 이 트랜잭션은 run lease만 기록하고, pair 잠금이 필요한 정산 반영은 claim commit 뒤 기존 pair→run 순서로 수행한다. 기존 정산 시도와 완료 수신자는 같은 실행 permit을 사용한다. ACK leader 하나만 pending ACK를 조회·전송·반영하며 이 작업도 같은 permit 안에서 수행한다. 결과마다 task나 추가 queue를 만들지 않으며, 종료 시 고정 수신자 전체를 함께 취소하고 drain한다.

완료 시도의 결과는 `ADVANCED`·`DEFERRED`·`DUPLICATE`·`NO_WORK`로 구분한다. 이미 반영된 같은 digest가 다시 전달되면 ACK token은 갱신하되 `DUPLICATE`로 분류하고, 소비자는 즉시 재실행하지 않고 기존 poll 간격만큼 쉰다. 완료 wake는 완료 소비자만 깨우며 dispatch 루프를 깨우지 않는다. 이벤트 적용은 해당 run의 완료가 실제로 준비됐을 때만 wake를 요청한다. 이미 due인 항목도 이전 알림이 유실됐을 수 있으므로 `available_at` 변화 여부가 아니라 커밋된 준비 상태를 기준으로 판단하며, 알림이 유실돼도 유한한 due scan이 회복한다.

DB 연결은 하나의 pool을 쓰고, 그 위에 상한은 하나만 둔다. 배경 작업이 동시에 잡을 수 있는 연결 수 B이며 기본값은 4다. 총량은 `DB_POOL_SIZE + DB_MAX_OVERFLOW`(기본 15) 그대로이고 별도 engine을 만들거나 DB 총 연결 상한을 중복 계산하지 않는다. **B는 배경 점유의 천장이지 예약이 아니다.** foreground 11 같은 연결 예약은 존재하지 않으며, 어느 쪽에도 최소 연결 수를 보장하지 않는다. 요청 경로는 permit을 받지 않는다. 물리 pool이 연결 가용성을, 기존 요청 소유권 100이 요청 수를 이미 제한하므로 그 앞에 semaphore를 하나 더 두면 무엇을 보호하는지 말할 수 없는 대기열만 늘어난다. HTTP 전용·control 전용 프로세스는 보호할 다른 역할이 없으므로 B가 pool 총량과 같고, 혼합 프로세스는 설정값이 요청에 쓸 몫을 남겨야 한다.

`GET /internal/capacity`의 `db_work`는 이 값을 `background_db_work`로 보고한다. 이름이 곧 범위이며 역할별 예약을 주장하지 않는다.

permit은 session을 열기 전에 받고 rollback·close·drain이 끝난 뒤 돌려준다. 취소된 본문이 permit만 반납하고 checkout을 남기는 일이 없다. permit은 task가 아니라 session에 속한다. 기존 session을 넘겨받은 helper는 permit을 다시 얻지 않고, 자기 session을 여는 child task는 부모의 permit을 물려받지 않고 자기 permit을 받는다. 역할은 실행 문맥이 정한다. 요청 경로가 기본이고 고정 loop(`_run`, 완료 소비자, ACK, 이벤트 소비자, 복구)만 진입점에서 background를 선언한다. 원격 HTTP 대기는 기존 REST lane이, 고정 작업 수는 고정 task 수가 계속 관리하며 DB permit은 DB 단계에만 걸린다.

역할 ContextVar는 분류에만 쓴다. 실행권을 물려주지 않으며, 자기 session을 여는 child task는 자기 permit을 새로 기다린다. 관측 대기는 어느 쪽으로도 세지 않는다. 정산을 기다리는 `/end` 100건이 동시에 대기해도 permit 0, checkout 0이며 다른 요청과 worker의 짧은 트랜잭션은 그대로 진행한다.

DB 연결 수로 크기를 정하던 `execution_budget` lane은 제거했다. 이 lane을 얻던 호출자는 모두 lifespan이 고정 수로 띄우는 loop였다. dispatch `run_one_due` `CALL_FINALIZATION_CONCURRENCY`개, 완료 소비자 같은 수, 그리고 완료 ACK·이벤트·이벤트 ACK·생성 복구 각 1개다. 기본 설정에서 이 8개 task가 15칸짜리 lane을 기다린 적은 없다. 즉 이 permit은 고정 task 수가 이미 만든 상한을 중복으로 표시했을 뿐이고, 동시에 DB 연결 수라는 단위로 원격 HTTP 대기까지 감쌌다. 제거 뒤 남는 상한은 세 가지다. task 수는 고정 loop 수가, DB 점유는 B가, 원격 HTTP는 기존 REST lane이 제한한다. 무제한 task는 생기지 않는다. **이것은 성능 개선이 아니라 보호 대상을 말할 수 없는 예산의 제거다.** `/internal/capacity`의 `control`은 항상 비어 있는 lane을 보고하는 대신 null이 된다.

`dispatch_queue` phase는 남지만 이제 permit 대기를 담지 않으므로 사실상 0에 가깝다. 대기가 있다면 그것은 소비자가 다른 명령을 처리하는 중이라 이 phase에 도달하지 못한 것이며, `runner_wait` 중첩 구간은 API 쪽에서 더 이상 나오지 않는다. Chat의 runner thread 대기는 실제 대기이므로 그대로 남는다.

고정 dispatch 소비자가 어떤 종류를 집는지는 이제 소비자마다의 교대 flag가 아니라 프로세스가 공유하는 하나의 rotation이 정한다. 종류는 `session`·`end`·`check` 셋이고, 소비자는 claim 전에 종류별 due 후보를 한 번의 읽기로 확인한 뒤 직전에 배정한 종류 다음부터 순서를 돌린다. **이 읽기는 잠금도 lease도 아니다.** 실제 소유권은 기존 `claim_due`·`claim_due_call_session`의 `FOR UPDATE SKIP LOCKED`가 정하며, 경쟁에서 밀린 소비자는 순서의 나머지 종류로 넘어가 슬롯을 낭비하지 않는다. 대기 중인 종류가 하나뿐이면 그 종류가 모든 슬롯을 그대로 쓴다.

**이 변경이 고치는 것은 `end`가 `check` 뒤에 줄 서던 문제다.** 두 종류는 한 테이블에 살고 due 시각만으로 정렬되므로, 먼저 due가 된 `check`가 아무리 많아도 그 전부가 빠질 때까지 방금 요청된 종료가 슬롯을 얻지 못했다. 상한은 하나도 올리지 않았고 소비자 수도 그대로다. `run_one_due`의 `run_id` 지정 호출은 이 rotation을 타지 않고 예전처럼 그 run만 집는다. **처리량 개선을 주장하지 않는다. 이 문단의 어떤 서술도 부하로 확인한 것이 아니다.**

요청이 바인딩을 기다린 이유는 `previous_call_barrier`·`session_due`·`session_http`·`identity_lookup`·`binding_commit`으로 나눈다. session 명령을 실행하는 소비자가 자기 단계를 공표하고, 기다리던 요청이 끝날 때 그 구간과 자기 대기 창의 겹침을 계산해 나눈다. **표본이 아니라 측정된 시간이다.** 어느 단계도 덮지 않은 시간은 명령이 실행 중이 아니었다는 뜻이므로 `session_due`로 두며 이것만이 API dispatch의 몫이다. `request_owner`의 binding 구간은 가장 오래 잡은 이유를 `reason`에, 전체 분해를 `reason_ms`에 담는다.

정리 대기는 `app/services/common/session_cleanup.py`의 공통 drain 하나로 수행한다. drain은 정리를 자기 task로 소유하고, 그 task가 끝날 때까지 도착한 취소를 모두 흡수한 뒤 마지막에 `CancelledError`를 다시 올린다. `asyncio.shield` 한 번으로는 부족하다. shield는 안쪽 close가 취소되는 것만 막고 바깥 task가 close 완료 전에 빠져나가는 것은 막지 못하므로, 그 순간 permit·lease·slot이 드라이버가 아직 연결을 쥔 채로 반환된다. 첫 취소든 정리 대기 중의 두 번째 취소든 결과는 같다.

정리는 같은 `session_cleanup.close_session`이 수행하며 다리(leg)가 둘이다. **본문이 취소되거나 마감을 넘긴 경우에는 close를 건너뛰고 바로 invalidate한다.** 방금 취소된 커서를 쥔 세션을 close하는 것이 정확히 걸리기 쉬운 경우이기 때문이며, worker가 원래 하던 방식과 같다. 그렇지 않은 경우에만 close를 시도하고, 실패하면 invalidate로 연결을 버린다.

**`DB_CLEANUP_TIMEOUT_SECONDS`는 정리 전체가 아니라 각 다리를 따로 제한한다.** 취소된 본문은 다리를 하나만 쓰므로 이 값 안에서 끝난다. close가 실패해 invalidate로 넘어가는 경우에는 다리를 둘 쓰므로 **최악의 경우 이 값의 두 배**가 걸릴 수 있다. 실패한 close는 성공으로 표시하지 않는다. invalidate까지 실패하면 그 예외를 올려 불확실한 연결을 닫힌 것으로 보고하지 않는다.

close 실패를 예외로 올릴지 여부는 호출자가 명시한 정책(`propagate_failure`)이다. worker는 올린다. 깨진 정리가 polling loop에 평범한 재시도 가능 오류처럼 보이면 안 되기 때문이다. 요청 경로는 올리지 않는다. 이미 commit에 성공한 요청이 자기 정리 문제로 500이 되면 안 되기 때문이며, 대신 예외를 돌려받아 기록하고 `session_cleanup.close_failed`로 센다. 어느 쪽이든 연결은 pool로 돌아가지 않고 버려진다.

`GET /internal/capacity`의 `db_work.session_cleanup.close_failed`가 그 누적 수다. **부하 중 걸린 close를 평범한 지연과 구분하려면 이 값을 먼저 봐야 한다.**

budget 객체는 event loop보다 오래 산다. loop가 바뀌면 semaphore는 새로 만든다. 끝난 loop에 걸린 대기자는 다시 깨울 수 없기 때문이다. 반면 counter는 무조건 초기화하지 않는다. 이전 loop의 소유자가 아직 물리 연결을 쥐고 있으면 그 수를 이어받는다. 초기화하면 드라이버가 연결을 쥔 상태를 비어 있는 것으로 보고하게 된다. 대기자 수만 0으로 되돌린다. 두 loop를 동시에 돌리는 것은 지원 계약 밖이며, 이어받은 소유자는 자기가 얻은 semaphore를 반환하므로 새 loop의 상한에 반영되지 않는다.

고정 loop 수를 DB 연결 수의 강제 최소값으로 보던 검증은 없앴다. loop는 DB 단계에서만 연결을 잡으므로, 남은 요구는 혼합 프로세스가 양쪽 역할에 쓸 수 있는 몫을 남기는 것뿐이다.

완료 반영 트랜잭션은 operation·run·회원·캐릭터·단계·요청 버전·digest를 확인한 뒤 관계 진행, 통화 종료, 중복 방지 결과와 ACK 의도를 함께 저장한다. 비즈니스 반영 커밋 뒤 ACK 전에 프로세스가 끝나도 새 token으로 재전달된 결과는 효과를 반복하지 않고 정확한 ACK만 보낸다. 이전 token이나 version은 ACK할 수 없다.

검증한 완료가 아직 접수된 generation 참조 때문에 `GENERATION_PENDING`이면 API는 무효과 retry와 로컬 claim 해제를 먼저 커밋한다. 그 상태를 다시 확인한 뒤 동일 token·version·digest로 `POST /internal/lifecycle-completions:release`를 호출한다. Chat은 현재의 만료 전 claim만 해제하고 기존 `available_at`에 1초 지연을 적용한다. release 응답 유실은 ACK가 아니므로 영속 retry가 남고 120초 completion lease 만료가 최종 복구 경계다. 알 수 없는 결과, 신원 충돌, 경쟁 claim, 이미 반영된 결과, 예외 또는 취소에는 release를 보내지 않는다.

## Durable Turn Reconciliation

`chat_stream_turn`의 `pending`·`streaming` 참조는 프로세스 메모리 큐 대신 DB의 다음 확인 시각을 따른다. 확인 작업은 예정 시각과 ID 순으로 한 번에 최대 32개를 claim한다. claim token과 lease가 쌍으로 존재해야 하며, 결과를 기록할 때 run·generation job·attempt·마지막 event·token을 다시 확인한다. lease가 만료되면 다른 작업자가 회수할 수 있고, 이전 소유자의 늦은 결과는 현재 상태를 덮지 못한다.

새 SSE POST는 검증한 첫 `accepted`의 generation job·attempt·실행 모드를 원장에 기록하고 같은 짧은 트랜잭션에서 해당 run의 terminal 확인을 예약한 뒤 HTTP 응답을 시작한다. 클라이언트가 이후 연결을 잃어도 작업자가 이 영속 기록을 이어서 확인한다. SSE 프레임은 접수 신원만 기록하며 대화 본문과 정본 이력은 유한 결과 조회에서만 만든다.

첫 opening의 유한 결과 조회가 뒤늦게 끝나도, 그 사이 완료된 후속 메시지를 이유로 인사 이력을 생략하지 않는다. 같은 run에서 opening보다 먼저 접수된 메시지가 이미 완료됐을 때만 기존의 늦은 opening 생략 규칙을 적용한다. 접수 순서는 바뀌지 않는 API 턴의 `created_at`으로 비교하며, 같은 시각만으로는 메시지가 먼저였다고 판단하지 않는다. PostgreSQL의 새 admission은 pair 잠금을 획득한 뒤 INSERT의 `clock_timestamp()`로 이 값을 기록하고 같은 `RETURNING`으로 읽는다. API replica의 시계 차이나 먼저 시작된 트랜잭션의 `now()`가 접수 순서를 뒤집지 않도록 하며, 추가 조회나 migration은 없다. SQLite의 기존 기본 시각과 다른 시각 필드는 유지한다. 복구한 인사는 정본 `occurredAt` 순서에 놓고 방의 최신 메시지를 과거 인사로 되돌리지 않는다. 같은 결과를 다시 조회해도 참조는 한 번만 만든다. 과거 행의 시각이나 이미 완료 처리된 누락 행을 자동으로 수정하지 않으며, 보완된 후보의 별도 검증이 필요하다.

Chat이 결과를 아직 찾지 못하면 같은 참조의 확인 간격을 1·2·4·8·16·30초로 늘린다. 명시적인 턴 복구나 종료 확인은 예정 시각을 기다리지 않지만 살아 있는 claim은 침범하지 않는다. 32개보다 많은 참조가 있어도 이력 조회는 이미 저장된 정본 이력을 반환하며, 남은 참조 때문에 전체 조회를 503으로 만들지 않는다. 다음 묶음은 별도 확인에서 이어간다.

유한 run의 `ABANDONED`와 완료된 FREE_CHAT에서 Chat이 닫힘을 확인하면, API는 회원·캐릭터 pair lock 아래 종료 장벽을 먼저 저장한다. 새 admission과 첫 run 연결은 같은 lock과 장벽을 확인하며, 닫힌 통화에 아직 연결되지 않은 행은 비재시도 실패 tombstone으로 남긴다. 그 뒤 새 원격 조회에서도 해당 요청이 없을 때만 접수되지 않은 참조를 퇴역시킨다. 정산을 반영하거나 판정 없는 종료를 확정할 때도 같은 lock 아래 미완료 참조가 없는지 다시 확인한다. 닫기 전의 캐시된 404나 일시적인 누락만으로 참조를 완료 처리하지 않는다.

회원·캐릭터별 영속 상한은 모든 replica가 공유하는 `pending`·`streaming` 행을 세며, 아직 run에 연결되지 않은 행도 포함한다. 같은 `client_message_id`의 진행 중·완료 재조회는 새 행을 만들지 않으므로 상한에서 면제된다. 실패한 턴을 다시 제출하면 `pending`으로 돌아가므로 예산을 사용한다. 새 메시지나 opening이 상한을 넘으면 upstream 호출과 SSE 시작 전에 `503 CHAT_STREAM_CAPACITY_EXCEEDED`, `retryable=true`, `Retry-After: 1`을 반환한다.

HTTP 취소는 관찰만 해제한다. 이미 시작한 짧은 DB 연산과 세션 정리는 아래 제한 안에서 기다린 뒤 취소를 전달하여 커서나 checkout 정리 작업을 남기지 않는다. 프로세스 종료로 시도가 취소되면 기존 lease가 만료된 뒤 복구한다. 각 시도의 시간 제한은 모든 원본 조회를 직렬로 수행하는 최악의 경우와 HTTP 입장 대기 및 원격 호출을 합산한다. 영속 재시도 횟수에는 상한을 추가하지 않는다. 기본 시도 제한 249.75초를 유지하고 DB 경계까지 반영한 lease는 402.75초다. 이전 189초와 HTTP 제한만 계산한 279.75초보다 길며, 공유 예약분 경합과 DB 취소 정리에 필요한 시간을 보수적으로 확보한다. 근거 없이 줄이지 않는다.

턴 reconciliation 묶음은 정산 시도와 별도의 monotonic 실행 제한을 claim 전에 시작한다. 기본 실행 제한은 `32 × (0.25초 REST 입장 대기 + 3초 원격 조회) + 15초 DB 트랜잭션 = 119초`다. 시간이 끝나면 새 원격 조회, 결과 저장, defer 또는 summary를 시작하지 않는다. 이미 실행 중인 DB 명령과 세션 정리만 제한 안에서 drain한다. claim lease는 실행 119초, 진행 중 DB 명령 15초, close·invalidate 정리 16초와 스케줄 여유 10초를 합친 160초다. 따라서 이전 소유자가 정리되는 동안 새 소유자가 같은 claim을 회수하지 않는다.

실행 제한에 걸린 비엄격 sweep는 `unfinished=true`, `next_due` 미상으로 끝내고, 처리하지 못한 claim은 lease 만료 뒤 회수한다. 이미 처리한 행의 결과와 해제된 claim은 그대로 유지된다. 현재 묶음에 들지 않은 33번째 이후 due 행은 160초짜리 묶음 lease에 묶이지 않아 다른 bounded sweep가 계속 처리할 수 있다. 엄격한 foreground 복구는 같은 상황에서 재시도 가능한 503을 반환한다.

## Finite Database Deadlines

| Environment | Default | Behavior |
|---|---:|---|
| `DB_POOL_TIMEOUT_SECONDS` | 2 | 연결 풀에서 checkout을 기다리는 시간을 제한한다. |
| `DB_CONNECT_TIMEOUT_SECONDS` | 3 | asyncpg 연결·인증 시간을 제한한다. |
| `DB_STATEMENT_TIMEOUT_SECONDS` | 5 | PostgreSQL의 각 SQL 실행 제한이며 연결 시 `statement_timeout`으로 적용한다. |
| `DB_LOCK_TIMEOUT_SECONDS` | 2 | PostgreSQL의 잠금 대기 제한이며 연결 시 `lock_timeout`으로 적용한다. |
| `DB_COMMAND_TIMEOUT_SECONDS` | 6 | asyncpg 명령의 클라이언트 제한으로 네트워크 응답 대기도 포함한다. |
| `DB_CLEANUP_TIMEOUT_SECONDS` | 8 | 세션 정리의 각 다리를 따로 제한한다. close와 실패 후 invalidate가 각각 이 값을 받으므로 최악의 경우 두 배가 걸린다. 취소된 본문은 invalidate 한 다리만 쓴다. |
| `CALL_FINALIZATION_DB_TIMEOUT_SECONDS` | 15 | 정산의 각 DB 명령 및 DB 세션 전체에 각각 적용한다. |

모든 값은 양수이며 유한해야 한다. 서버 SQL·잠금 제한은 최소 1ms다. 잠금 제한은 SQL 제한 이하, SQL 제한은 클라이언트 명령 제한 미만이어야 한다. 정산 DB 제한은 풀 대기 + 연결 + 클라이언트 명령 제한보다 커야 한다. 정리 제한은 명령 제한에 asyncpg 어댑터의 연결 종료 여유 2초를 더한 값 이상이어야 한다. 관계가 맞지 않으면 앱 설정을 거절한다. 앱의 PostgreSQL 런타임 엔진에 직접 적용하므로 운영 서버의 미확인 기본값에 의존하지 않는다. 기존 풀 크기 5개와 추가 연결 10개는 유지한다. migration용 동기 엔진은 이 설정을 사용하지 않는다.

정산 DB 명령은 소유한 별도 task에서 제한 시간을 적용하고, 부모가 취소되어도 그 task가 끝날 때까지 기다린다. DB 세션 전체에도 같은 제한을 두므로 짧은 명령을 여러 번 수행하며 시간을 계속 늘릴 수 없다. 시간 초과·취소된 세션은 연결을 폐기하며, 일반 close 실패도 제한된 invalidate로 마무리한다. asyncpg 어댑터는 graceful close의 제한 초과·취소 시 연결을 강제 종료한다. 정상 조회의 취소가 SQLite 커서를 남기던 회귀도 유지하여 검사한다. SQLite에는 asyncpg 전용 인자를 보내지 않고 자체 lock wait만 설정하며, 메모리 SQLite에는 queue pool 인자를 보내지 않는다.

세션 본문에서 받은 취소는 정리의 시간 초과나 연결 오류가 있어도 유지한다. 정리 오류는 타입만 기록한 뒤 `CancelledError`를 다시 전달한다. 따라서 작업자 종료를 일반 재시도 오류로 오인하여 polling을 계속하지 않는다. 취소와 invalidate 시간 초과가 겹치는 실제 작업자 종료도 별도 회귀 검사로 보호한다.

lease는 DB 시각을 읽은 claim부터 완료 기록까지를 보호한다. DB 작업 제한을 `D`, 두 번의 정리 제한 합을 `C`, 시도 제한을 `A`라 하면 세션 여유는 `T=2D+C`다. lease는 `max(90, A+2T+D+C+30)`으로 계산한다. 두 세션은 claim 커밋과 시도 종료 후 재시도 기록이며, 중간 `D+C`는 시도 취소 시 진행 중인 DB 작업의 drain과 정리다. 기본값은 `D=15`, `C=16`, `T=46`, `A=249.75`이므로 lease는 402.75초다. 시도 중 DB 세션들은 시도 제한 안에서 수행된다. DB 장애로 재시도 기록도 실패하면 이미 커밋한 lease가 만료된 뒤 다시 claim하므로 승인된 의도를 버리지 않는다.

서버의 SQL 제한은 정산 외 런타임 조회에도 적용한다. 5초를 넘는 쿼리는 실패하므로 배포 전 느린 쿼리를 확인하고, 조정할 때는 위 제한 관계를 함께 유지한다. 프로세스가 강제 종료되면 DB 작업 완료를 기다릴 수 없지만, 기존 원장의 lease token·요청 버전 검증으로 중복 반영을 막는다.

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

Chat의 신뢰된 오류는 허용된 상태·코드·필드 조합과 16 KiB 이하 JSON envelope만 받아들인다. `message`와 run 메타데이터는 형식을 검증하는 데만 사용하고 공개 응답에는 오류 코드와 `retryable`만 보존한다. 429·503의 유효한 `Retry-After`는 클라이언트까지 전달한다. 알 수 없는 코드, 예상과 다른 필드, 과대한 본문은 내부 문구나 원문을 노출하지 않고 `502 CHAT_STREAM_UNAVAILABLE`로 정규화한다.

### Attempt-targeted Retry

API가 Chat에 보내는 비공개 message와 opening 요청에는 양의 정수 `targetAttempt`를 포함한다. Chat은 지정된 attempt만 시작하거나 재생한다. attempt 2의 중복 요청이 attempt 3을 자동으로 시작해서는 안 된다. 이 필드는 내부 서비스 계약이며 공개 iOS 요청·SSE 계약을 바꾸지 않는다.

API는 Chat POST 전에 유한한 preflight를 수행한다. 신규 요청임이 확인되면 attempt 1을 지정한다. 기존 요청은 이미 알고 있는 접수 또는 terminal 증거로 현재 attempt와 재생·재시도 target을 정한다. 현재 실행 중이거나 접수 여부가 불명확하면 재시도 가능한 응답을 반환하고 POST하지 않는다. 실패한 attempt `N`을 `PENDING`으로 되돌릴 때 회원·캐릭터별 미완료 상한 64개의 자리를 예약하고, `N+1`을 영속적인 target으로 유지해 프로세스가 중단돼도 같은 요청을 보낸다.

각 요청은 finite preflight 전에 보낼 수 있는 최대 attempt를 고정한다. 경쟁 요청이 그 사이 더 새 실패를 반영해도 이 요청은 최대값을 넘는 attempt를 승인하지 않는다. 원장이 이미 최대값보다 앞서 있으면 Chat에 POST하지 않고 재시도 가능한 409를 반환한다. preflight가 실행 중이거나 불명확한 target도 POST하지 않는다. Chat은 같은 target 요청에서 기존 접수 또는 terminal을 재생하고 다음 attempt를 만들지 않는다. API는 변경 불가능한 completed·nonretryable failed terminal을 정확한 target으로 재생하며 새 provider 실행과 새 pair 용량을 만들지 않는다.

재시도 `PENDING` 참조를 나이만으로 삭제하거나 용량에서 빼지 않는다. 이전 POST가 늦게 도착할 수 있으므로 정확한 target의 결과 또는 확인된 close/end로만 해소한다. 별도 provider generation worker와 만료 전 admission은 이 계약에 포함하지 않는다.

닫힌 run의 정리는 검증된 원격 settlement, `ABANDONED`, 또는 FREE_CHAT `COMPLETED` 뒤에만 이전 FAILED target과 정확히 일치하는 예약을 해제한다. 종료 의도나 API의 force/close 장벽만으로 해제하지 않는다. pair 잠금, 턴 행 잠금, 활성 reconciliation claim과 job·attempt·terminal 신원을 다시 확인해 늦은 새 접수를 지우지 않는다. 기존 데이터의 attempt 공백은 추측하거나 새 POST로 메우지 않고 재시도 가능한 진단 오류로 fail closed한다. 이 변경은 과거 공백을 자동 복구하지 않는다.

`/calls/{id}/end`의 200은 완료된 정산 또는 검증된 finite `CLOSE_WITHOUT_SETTLEMENT` 결과가 반영된 종료만 의미한다. 원격 용량 부족이나 지연이 발생해도 수락한 종료 의도와 정확한 run 신원을 유지하고 재시도한다. 미완료 상태를 200이나 202로 바꾸지 않는다.

## Verification And Rollout

현재 candidate의 source pin은 Chat `675e56d`, API `4873632`다. 이 pin에 lifecycle 명령, 고정 완료 수신자, 멱등 반영·ACK, generation-pending defer·release와 history batch가 구현되어 있다. `CHAT_HISTORY_BATCH_ENABLED`, `CHAT_LIFECYCLE_COMMANDS_ENABLED`, `RQC_LIFECYCLE_COMMANDS_ENABLED`는 모두 기본값 false이며 원격 배포·설정·데이터는 변경하지 않았다.

가짜 제공자와 전용 PostgreSQL 환경에서 독립 이력 요청의 공유 상한, 정산 예약분, queue 초과와 취소, 실제 DB checkout 반환, lifecycle 명령의 멱등 반영, commit 후 ACK 전 복구, 완료 defer·release·reclaim, 고정 완료 수신자의 공유 실행 상한을 검사했다. API 전체 suite 1,047개, Chat general suite 2,858개, Chat PostgreSQL suite 459개(`b9dc7ef`), capacity tooling 383개가 통과했다. 유료 실모델 호출은 검증에 사용하지 않았다.

최종 로컬 합성 workload의 `high100-02`는 100명 활성, 6.67 TPS, 120초 조건에서 800/800 turn, 실패 0건으로 통과했다. server-added latency p95는 196.216ms, `/end` latency p95는 2,120.986ms였다. `normal1000-03`은 1,000 logical calls, 300 actors, 15 TPS, 300초 조건에서 계획한 4,500 turn 중 4,468개를 시작하고 32개를 놓쳤으며, HTTP 실패 attempt 292개(opening 145, message 14, end 133)로 실패했다. server-added latency p95는 1,301.429ms, `/end` latency p95는 17,027.803ms였다. 상세 aggregate 결과는 sibling Chat 저장소의 `docs/durable-lifecycle-results-20260909.md`에 보존한다.

따라서 100명 고부하 범위의 구현·정합성 근거는 통과했지만 동시 통화 1,000명의 일관된 경험은 qualification을 통과하지 못했다. 원격의 과거 48 KiB 초과 결과, 실제 provider 할당량, 실제 iOS 흐름은 아직 미확인 위험이며 flag를 활성화할 근거가 아니다.

### Historical Workload Evidence

아래 세 문단은 현재 lifecycle candidate 전의 API 측 시험 기록을 그대로 보존한 것이다. 현재 구현의 최종 qualification 결과로 해석하지 않는다.

2026-09-09 로컬 합성 시험에서 Chat `ea8a6e5`, API `c918205` 조합은 연결 100명 중 활성 30명이 120초 동안 1.5턴/초를 보내는 일반 workload의 180/180턴과, 연결·활성 100명이 120초 동안 6.667턴/초를 보내는 high-100 workload의 800/800턴을 모두 성공했다. 두 시험 모두 누락과 오류는 0이었다. high-100의 서버 추가 지연 p95는 168.207ms, 전체 응답 p95는 676.830ms였다. 생성 0.5초와 평가는 1초로 고정한 가짜 제공자 결과이며 065의 영속 스케줄과 pair 상한을 포함하지 않은 선행 결과다.

초당 20턴 과부하 시험은 오류 parser 문제로 실패했고, 동시에 오래된 미완료 참조가 새 복구 대상을 가리는 starvation을 드러냈다. 후속 `faults100-065-01`도 실패했다. 총 630개 요청 중 55개가 실패했고 33개는 예상 밖 실패였다. disconnect 재시도에서 Chat은 attempt 2를 접수했지만 API 원장은 이전 attempt 1을 `STREAMING`으로 유지해, API가 첫 `accepted`를 신원 불일치로 판단하고 `502 UPSTREAM_PROTOCOL_ERROR`를 반환했다. 이 결과의 `passed=false`를 보존하며 065 통과 근거로 사용하지 않는다.

parser와 065 스케줄 변경 및 attempt-targeted retry를 모두 포함한 동일한 live workload 재검증은 아직 완료하지 않았다. 1,000명, 실제 provider 할당량, 실제 iOS 동작도 검증하지 않았다. 위 로컬 수치를 이 세 범위의 준비 완료 근거로 사용하지 않는다.

배포 전 API migration `070_chat_lifecycle_commands`와 Chat migration `0014_lifecycle_commands`를 적용한다. `CHAT_HISTORY_BATCH_ENABLED`, `CHAT_LIFECYCLE_COMMANDS_ENABLED`, Chat의 `RQC_LIFECYCLE_COMMANDS_ENABLED`는 모두 기본값 false를 유지한다. lifecycle 명령을 켜기 전에 모든 API replica를 dispatched 작업, completion claim·ACK·release를 이해하는 호환 버전으로 교체한다. 구 API worker와 새 Chat 명령 실행을 동시에 활성화하지 않는다.

rollback은 새 명령 접수 flag를 false로 되돌리는 것부터 시작한다. 이미 접수된 명령이나 미ACK 완료가 있으면 API 완료 소비자와 Chat 명령 consumer·assessment projector를 유지하여 모두 drain한 뒤 schema downgrade를 검토한다. pending 또는 미ACK 명령이 남은 상태에서는 migration을 되돌리지 않는다.

`CHAT_HISTORY_BATCH_ENABLED`를 켜기 전에 원격에 보존된 과거 결과 중 compact UTF-8 본문이 48 KiB를 넘는 항목을 조사하고 처리 방침을 확정한다. flag가 true일 때 point fallback은 없으므로 이 조사를 로컬 신규 데이터 검사로 대신하지 않는다. 공개 오류 fixture와 실제 iOS의 message·opening·end·retry 흐름도 원격 환경에서 확인한다.

운영 강제 적용 전에 제공자·키·할당량 그룹별 총 RPM·TPM과 프로세스 수를 확인하고 Chat과 API 할당량을 합산한다. 확인되지 않은 값이 있으면 shadow를 유지한다.

## Process Roles

`API_PROCESS_ROLE`은 `http`, `control`, `combined`를 허용한다. 기본값 `combined`는 기존 로컬 실행을 유지한다. `http`는 공개 경로와 SSE를 제공하고 요청 관찰자만 실행한다. 관찰자는 `CALL_FINALIZATION_MAX_OBSERVERS` 한도 안에서 다른 프로세스가 커밋한 통화 생성·종료 변경을 조회한다. 생성 복구, 정산, lifecycle 완료, receipt 소비자는 시작하지 않는다. `control`은 이 소비자들을 실행하고 health 경로만 제공하며 SSE 연결 풀을 만들지 않는다. 역할은 시작 시 결정되고 실행 중 바꾸지 않는다.

HTTP replica를 1개에서 2개 또는 4개로 늘려도 durable poller 수는 증가하지 않는다. control/combined 프로세스를 늘리면 실행 슬롯과 REST/DB 연결 예산도 증가하므로 fleet의 replica·process·surge를 포함한 총량 검증이 필요하다. 이 역할 설정 자체는 분산 semaphore가 아니다. 기존 전체 control 슬롯 수를 고정한 상태에서 역할을 분리하고 A6 fleet 검사를 함께 적용한다. combined를 여러 replica에서 실행하는 경우도 같은 검증 대상이다.

완료 소비와 ACK 경로는 일반 복구와 별도의 task로 유지하며 기존 공용 실행·REST 예산을 사용한다. 종료 시 worker task와 그 DB 정리를 먼저 기다리고 HTTP 연결 및 DB engine을 닫는다. HTTP 관찰자 취소는 control 작업을 취소하지 않는다. 이미 접수된 작업의 receipt/completion 소비와 ACK가 남아 있으면 feature flag를 꺼도 호환 control 프로세스를 유지한다. 역할 rollback은 남은 작업을 처리할 control 또는 combined 용량을 먼저 확보한 뒤 진행한다.

`tests/test_control_role_budget.py`는 역할 검증, HTTP replica별 일정한 소비자 수, 외부 커밋 관찰, health-only control 경로, SSE 풀 생략, 종료 순서를 확인한다. 이는 실제 다중 호스트 처리량이나 1,000명 부하의 증거를 대신하지 않는다.

## Protocol Enrollment During Rollback

`CHAT_RUN_EVENTS_ENABLED=false`는 새 최적화 경로의 도입을 멈추지만 이미 등록된 데이터베이스의 호환 이벤트 소비를 중단하지 않는다. control projection이나 receipt가 하나라도 남아 있으면 고정된 control 소비자가 후속 사실을 계속 확인한다. 아직 receipt가 없는 소유된 미완료 generation도 배출 대상이다. 조회는 기본 키 또는 소유권 인덱스를 이용한 제한된 존재 확인이며, run마다 소비자를 만들지 않는다. 기존 receipt를 모두 ACK한 뒤 늦게 도착하는 종료 상태도 이 경로로 반영한다. 이전 바이너리로 되돌리기 전에는 Chat publisher를 먼저 정지하고 등록된 작업과 사실을 모두 배출해야 한다.

## Phase Capacity and Fleet Startup

`CHAT_STREAM_MAX_CONCURRENT_STREAMS`는 전체 요청 소유권 상한이다. `CHAT_STREAM_MAX_PREPARING_REQUESTS`와 `CHAT_STREAM_MAX_ACTIVE_STREAMS`는 준비 단계와 활성 스트림의 독립 상한이며, 생략하면 전체 상한을 따른다. 연결 대기에는 자체 상한이 없고 전체 요청 소유권만 적용된다 — 대기자 수는 이미 요청 소유권 안에 있으므로 새로 여는 자원이 없다. 단계 전환은 같은 잠금 안에서 목적지 여유를 확인하고 기존 소유권을 이전한다. 목적지가 가득 차면 소유권을 잃거나 중복 획득하지 않고 재시도 가능한 503을 반환한다. 기본값 100은 측정으로 검증한 처리량이 아니다.

`DB_POOL_SIZE`와 `DB_MAX_OVERFLOW`는 PostgreSQL 엔진의 실제 프로세스별 풀 크기를 정한다. 기본값은 기존의 5와 10을 유지한다. HTTP replica를 늘리면서 전체 DB 예산을 고정하려면 각 프로세스의 이 값을 함께 조정해야 한다.

`http`와 `control` 역할은 시작할 때 `API_FLEET_BUDGET_MANIFEST` 및 `API_FLEET_PROCESS_GROUP`을 요구한다. 기존 로컬 `combined` 실행은 manifest 없이 유지할 수 있다. manifest는 최대 64 KiB의 JSON이며 `{version:1, groups:[...], limits:{...}}` 형식이다. `groups`는 `ProcessGroup`, `limits`는 `FleetLimits` 필드를 사용한다. 단계별 필드는 `preparing_slots`, `active_stream_slots`이며 선택한 그룹의 모든 실행 자원은 실제 설정과 정확히 일치해야 한다. control 그룹의 HTTP 소유권·단계·provider 자원은 0이다. `replicas`에는 자동 확장의 최대 계획 수를 적고, `workers`, `surge`, `draining`까지 포함한 최댓값으로 예산을 합산한다. control 역할도 증가하면 전역 실행 예산에 합산되므로 HTTP 확장에 따라 control 실행 수가 함께 늘어나는 잘못된 계획은 기동 시 거부한다.

이 검증은 선언된 배포 계획의 자원 상한을 확인한다. 실제 배포 목록을 조회하거나 여러 프로세스에 걸쳐 실행 권한을 조정하지 않는다. `fd_baseline`은 선언값이며 측정값이 아니다. 선언한 `fd_limit`이 실제 프로세스의 OS soft limit을 넘으면 시작하지 않는다. relay payload와 입력 프레임의 합계는 RSS가 아니므로 실제 메모리, 연결 분포 및 지연은 별도 부하 시험으로 확인해야 한다.

## Process Capacity Observation

`GET /internal/capacity`는 기존 `X-RQC-Internal-Token` 인증을 요구하며 모든 역할에서 제공한다. 응답에는 UTC 관측 시각, PID, 역할, manifest 그룹·버전, 단계별 현재 점유와 거부 횟수, 유지 중인 relay 바이트, DB 풀 점유, 고정 REST·control·provider 예산의 대기 누계가 들어간다. 조회 자체는 DB나 외부 서비스를 호출하지 않는다. 식별자·대화 본문을 수집하지 않고 고정된 필드만 반환한다.

`budget_queue_wait`는 프로세스가 시작된 뒤 예산 획득을 기다린 시간의 누계·최댓값·평균이다. 실제 HTTP 풀이나 DB checkout 지연을 뜻하지 않는다. 측정하지 않은 `db_checkout_wait_ms`는 `null`로 반환한다. 이 응답은 프로세스별 관측값이며 fleet 합계나 RSS·FD 실측값을 주장하지 않는다.

`preparing_requests`는 binding 대기를 포함한 전체 pre-stream 소유권이며 준비 상한도 이 합계에 적용된다. 서로 겹치지 않는 단계별 합계를 구할 때는 `preparing_without_binding + binding_waiters + active_streams`를 사용한다. 이 합계는 `request_owners`와 같다.

### Owned-turn replay during call finalization

An existing turn's GET events request resolves character eligibility and exact
member/character/turn ownership without opening a room or capturing a newly
admitted call. Its room and call identifiers come from the stored turn. Pending
end requests and ended calls therefore do not block observation of already
accepted generation. New message/opening admission retains its lifecycle gate.
Cursor validation and upstream owner/run selection are unchanged. This read
path does not create jobs, turns, rooms, or finalization effects.

### Actual downstream send deadlines

Request logging and security headers use direct ASGI send wrappers. They do not
insert `BaseHTTPMiddleware` response channels between the managed SSE response
and the server send. The existing relay deadline therefore covers the actual
server send, and its request lease remains owned while that send is blocked.
Header/body/final-send regressions exercise the full application middleware
stack with both ASGI response paths and no client disconnect. Request logging
still records response-start latency, not total stream duration.

These application tests establish bounded request cleanup; actual TCP transport
closure is checked separately by the no-read probe and must not be inferred
from released application counters alone.

### Bounded transport disposal

The Docker and local Compose commands now use `python -m app.server`. This
retains Uvicorn's automatic parser preference (installed httptools, otherwise
h11), app import, lifespan/loop defaults, host and port. Both production parser
classes provide the same internal `rqc.response_abort` ASGI capability.

A bounded managed response invokes that capability when its observer detaches
or a response send fails or times out. The server aborts the transport instead
of waiting for a graceful close to flush an unread TCP buffer. Buffered bytes
are discarded; the observer does not invent a public terminal event. Canonical
generation remains owned by Chat and can be recovered through the same turn.
Normal completed responses and legacy responses without a relay observer keep
the existing close behavior.

The capability is tied to the exact request cycle and current response
generation, invalidated on completion or connection loss, and removed from the
scope on exit. It holds weak references to the protocol and cycle. No new task,
timer, queue, or connection is created. Tests cover both parsers, stalled
header/body/final sends through the full app, and stale keep-alive callbacks.
Actual TCP closure remains a separate live-probe gate until measured.

Direct third-party ASGI launchers retain application send timeouts but do not
provide this server-specific transport-abort guarantee. Runtime command
overrides requiring bounded socket disposal must use `app.server` or the
exported production protocol classes. No deployment configuration outside this
repository has been changed.

### Completion deferral due times and diagnostics

Migration `076_lifecycle_completion_inbox` stores a validated completion payload
and first receipt time on the existing run. A future local due time retains this
proof without releasing and reclaiming it remotely. Fixed consumers scan the
inbox after restart and flag rollback, using the existing execution lease and
request-version fences. Business application compacts the payload and commits
the result digest and ACK intent atomically. A redelivery can refresh the remote
ACK token without replacing an active local execution lease or immutable result.

The optional completion envelope `runState` contains the exact persisted terminal
RUN_STATE event (including its original version, timestamp, and digest). It uses
the normal receipt/projection application path; missing turns and cursor gaps
still defer settlement. Producers may omit an already-ACKed state, and old
completion envelopes remain supported. Upgrade the API schema and all API
readers before enabling a Chat producer that emits this new envelope field.
Before downgrading migration 076, drain every nonempty completion inbox.

One fixed event ACK loop and one fixed completion ACK loop run independently of
receipt/application work. Event ACKs use one HTTP request and one transaction per
batch of up to 20; only exact references proven by the response are cleared.
Control role capacity validation requires `2 * call_finalization_concurrency + 4`
execution slots. The physical pool/execution budget and service process counts
are unchanged. Normal completion retries honor all persisted future due times.

`/internal/capacity` includes fixed `completion_pending` counters, capped at one
million per reason and reset on process restart. Existing completion events use
the same bounded diagnostic reasons: `unfinished_reference`, `control_missing`,
`control_nonterminal`, `admission_open`, `cursor_gap`, `local_due_future`, or the
legacy fallback `generation_pending`. They count deferred attempts, not unique
calls, and contain no user/run identifiers. Readiness reasons are derived from
already-read rows; no diagnostic query or persistent per-run state is added.

Terminal RUN_STATE projection is committed even when its receipt is deferred
for unfinished generation. Chat's predecessor ordering applies only between
RUN_STATE events; generation terminal receipts remain independently claimable.
A deferred state receipt therefore does not itself prevent the generation
receipt needed to advance the local contiguous cursor.

A newly applied generation receipt or ready terminal state advances an existing
`GENERATION_PENDING` completion retry to database time once the local unfinished
reference and projection fences are clear. This includes FREE close requests,
whose accepted request version must not be incremented. Incomplete prerequisites
retain their durable due time; duplicate applied receipts do not reset it, and
running completion leases remain untouched. The existing post-commit wake then
makes the fixed completion worker eligible to claim promptly. Accepted completion
cutoff validation still runs during application; this wake does not weaken it.

## Completion Phase Diagnostics

The protected `/internal/capacity` response includes `completion_phases` with
process-local cumulative `counters` and the latest 64 scalar `recent` records.
The fixed phases are `loop`, `permit`, `ack_batch`, `pending_lookup`,
`remote_claim`, `local_claim`, `closed_reconciliation`, `readiness`, `apply`,
`retry`, `release`, and `backoff`. The seven outcomes are `requested`,
`acquired`, `completed`, `rejected`, `error`, `timeout`, and `cancelled`.
No call, member, run, claim, exception message, or payload is retained.

`permit.acquired` measures acquisition wait. `permit.completed` measures held
time through context exit, including unsuccessful operations; it does not mean
business completion. Nested phase durations overlap and must not be summed as
independent wall time. `backoff` measures the existing sleep or wake wait,
separately retaining scheduled milliseconds and fixed-label trigger totals.
These totals distinguish rejected-loop backoff from completed-loop backoff even
when the recent tail has rotated. Completed-loop backoff includes empty polls
and successful work; it is not a dedicated idle-work counter.

Counters saturate at 1,000,000 events/items and 1e12 cumulative milliseconds.
Each aggregate and backoff trigger exposes `saturated`; a capped counter's flat
delta must not be interpreted as inactivity. Individual durations are bounded
at one day and item counts at 20. At most 84 phase/outcome aggregates and seven
trigger labels per backoff aggregate exist. Snapshot copies cannot mutate the
collector. The recent tail is not a latency distribution.

Instrumentation adds no queries, tasks, timers, capacity, retry policy, claim
release, or wake scheduling. Exceptions and cancellation retain their original
identity; a handled child error cannot label a later unrelated timeout. These
measurements describe execution phases, not database commit timestamps.
