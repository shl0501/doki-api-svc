# Chat projection delivery

## 목적과 정본

chat-svc는 generation 실행과 terminal outbox의 정본이다. api-svc는 사용자·캐릭터·대화방
원장을 소유하고, chat-svc가 확정한 terminal event를 `ChattingHistory` projection으로
반영한다. 실시간 응답은 chat-svc의 inline SSE가 담당한다. result-delivery worker는 사용자
응답 경로에 들어가지 않으며, 이미 커밋된 결과를 복구 가능하게 전달하는 역할만 갖는다.

```text
chat-svc inline generation
  -> terminal event + terminal_delivery_jobs (one transaction)
  -> turn-result-delivery-worker (per-user ordered claim)
  -> POST /internal/chat-stream/turns/terminal
  -> api-svc ChatStreamTurn + ChattingHistory (one locked transaction)
```

## 내부 endpoint 계약

`POST /internal/chat-stream/turns/terminal`은 internal token을 요구한다. 요청 identity는
`clientMessageId`, `runId`, `generationJobId`, `generationAttempt`, `eventId`와
`executionMode`로 구성된다. `occurredAt`은 optional offset-aware ISO-8601이며, 누락되면
api-svc 수신 시각을 사용한다. offset 없는 값은 persistence 전에 422로 거절한다.

성공 outcome은 다음 세 가지다.

- `new`: 동일 terminal event를 처음 반영했다.
- `replay`: 동일 terminal `eventId`를 다시 받았으며 완전한 no-op으로 처리했다.
- `obsolete`: 더 최신 attempt가 이미 존재해 과거 결과를 부작용 없이 승인했다.

같은 attempt에서 run/job/mode/event identity가 다르거나 허용되지 않은 attempt jump이면
HTTP 409와 `detail.code=GENERATION_IDENTITY_CONFLICT`를 반환한다. 이는 obsolete가 아니며
history, finalize, terminal log와 ledger mutation을 만들지 않는다.

attempt binding, terminal validation, history insert와 terminal ledger 전이는 하나의 row lock과
트랜잭션에서 수행한다. malformed retry가 attempt만 앞당기거나, 동시 retry가 classification과
persistence 사이를 추월할 수 없다.

## 사건 순서와 pagination

`ChattingHistory.occurred_at`은 사건이 확정된 시각이다. legacy row는 nullable이며 읽기 시
`created_at`으로 fallback한다. 대화 목록과 마지막 메시지는 다음 logical key를 사용한다.

```text
(COALESCE(occurred_at, created_at), id)
```

compound cursor는 이 timestamp와 row ID를 함께 담는다. api-svc는 cursor ID가 양의 signed
BIGINT 범위인지, 요청 room의 실제 row인지, payload timestamp가 그 row의 logical time과
일치하는지 검증한다. 배포 전에 발급된 ID-only cursor는 호환을 위해 계속 허용한다.

`last_chatting_id`는 room lock 아래 같은 logical key를 비교해 앞으로만 이동한다. 늦게 도착한
과거 event나 replay가 포인터를 되감지 않는다.

## 배포 순서

1. `052_chatting_history_occurred_at` migration을 적용하고 `alembic heads`가 하나인지 확인한다.
2. 새 internal endpoint/projection application을 배포한다.
3. chat-svc `0003_ordered_terminal_delivery` migration과 새 image를 준비한다.
4. infra에서 private API DNS/token과 result-delivery ECS service를 만든다.
5. deployments inventory를 sync한 뒤 chat-svc API, assessment-worker와
   turn-result-delivery-worker를 같은 digest로 배포한다.
6. queue 상태/oldest age, obsolete, identity conflict, projection latency와 duplicate history를
   관찰한다.

## rollback과 운영 확인

application rollback 시 `occurred_at` column이나 chat-svc outbox migration을 즉시 내리지
않는다. 새 worker를 먼저 drain해 신·구 process가 동시에 claim하지 않게 하고, 검증된 이전
application image로 복귀한다. nullable occurrence와 optional request field가 혼합 배포를
허용한다.

운영 중에는 같은 사용자의 `RUNNING` outbox가 둘 이상인지, queue oldest age가 5분을
넘는지, `DEAD`와 lease recovery가 증가하는지 확인한다. 동일 terminal event의 replay는
history 수와 ledger timestamp를 바꾸지 않아야 한다. staging 복구 시험에서는 같은 사용자의
두 턴과 다른 사용자의 한 턴을 겹쳐 보내고 api-svc를 일시 중지해 user lane 격리, 논리 순서,
history 단일 생성과 최신 pointer를 확인한다.
