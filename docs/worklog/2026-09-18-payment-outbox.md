# Payment preparation recovery and outbox

## Outcome

PortOne 단건 결제의 사전등록 중간 장애와 결제 완료 후 메일 발송을 durable state로
바꿨다. 작업은 원격 `origin/main`과 정확히 같은 커밋에서 만든
`codex/payment-outbox` 브랜치의 격리 clone에서 진행했다. 기존 로컬 작업 트리는
수정하지 않았다.

## Invariants

- 클라이언트는 패키지 id와 `Idempotency-Key`만 보낸다. 금액·상품명·지급 크레딧은
  서버 snapshot이 정한다. 헤더가 없는 구형 클라이언트에는 서버가 키를 생성한다.
- 주문은 먼저 `PREPARING`으로 커밋되고 PortOne 사전등록 성공 뒤에만 `READY`가 된다.
- PortOne HTTP 호출 중에는 DB transaction이나 payment row lock을 잡지 않는다.
- 결제 확정, 크레딧 지급, `payment.receipt.email` outbox INSERT는 하나의 DB
  transaction이다.
- worker는 `FOR UPDATE SKIP LOCKED`와 만료 lease로 작업을 claim한다. 메일 공급자가
  수락한 뒤에만 `SENT`로 바꾸며 실패는 backoff 후 재시도한다.
- `PAYMENT_EMAIL_FROM`이 비어 있으면 메일을 성공 처리하지 않고 `PENDING`으로 보존한다.

## Migration and operations

- migration: `081_payment_outbox`
- 새 설정: `PAYMENT_WORKER_*`, `PAYMENT_EMAIL_FROM`, `PAYMENT_EMAIL_REGION`
- 메일 어댑터: AWS SES v2. `PAYMENT_EMAIL_FROM`은 SES verified identity여야 한다.
- 대기 outbox 또는 `PREPARING` 주문이 있으면 downgrade를 거부한다.

## Verification

- 기존 결제/관리자 API와 신규 멱등성·outbox·worker 테스트 통과.
- 실제 PostgreSQL 임시 DB에서 081 upgrade/downgrade와 lossy downgrade 차단 통과.
- 실제 PortOne 결제와 SES 발송은 키·채널·verified sender가 없어 수행하지 않았다.
