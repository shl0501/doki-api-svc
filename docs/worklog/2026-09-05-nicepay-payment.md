# 나이스페이(NICEPAY API v1) 결제 연동

## 무엇을 바꿨나

크레딧 충전에 나이스페이를 붙였다. 일반결제(결제창 인증 → 서버승인)와
정기결제(빌링키) 둘 다. 커밋 해시: (아직 커밋 전 — 작업 트리 상태)

- `app/services/payment/` 신설 — 서명·HTTP 클라이언트·승인·취소·웹훅·빌링
- `app/services/credit/ledger.py` 신설 — 크레딧 적립·회수. 이 레포에 **처음 생긴
  크레딧 쓰기 경로**다. 그전까지 `services/credit` 는 조회만 있었다.
- `app/api/routes/payments.py` 신설 — `/api/v1/payments/*`
- `payment` 표 확장 + `billing_key`·`payment_webhook` 신설 (`052_nicepay_payment`)
- `app/config.py` 에 `NICEPAY_*`·`CREDIT_BONUS_EXPIRE_DAYS`

## 왜

`payment` 표는 ERD 초기부터 있었지만 어떤 PG 에도 연결된 적이 없어 승인·취소를
적을 칸이 없었다. `credit_package` 도 조회만 열려 있었다. 즉 "팔 물건과 원장은
있는데 파는 길이 없는" 상태였다.

판단이 갈렸던 자리만 적는다.

**금액을 클라이언트에서 받지 않는다.** `/payments/prepare` 는 패키지 id 만 받고
금액은 `credit_package.price` 에서 읽어 `payment` 행에 박는다. 결제창이 돌려준
금액이 그 값과 다르면 승인 호출까지 가지 않는다. 클라이언트가 금액을 보내면
그 값을 믿을지 매번 판단해야 하는데, 아예 받지 않으면 판단할 일이 없다.

**승인 전에 `approving` 을 커밋한다.** 승인 호출은 길면 30초다. 그 사이 프로세스가
죽으면 DB 는 `ready` 로 되돌아가는데 카드에서는 돈이 빠져 있다. `approving` 흔적을
먼저 남겨야 웹훅이 뒤늦게 구해 낼 수 있다(`test_webhook_rescues_payment_stuck_in_approving`).

**타임아웃을 실패로 적지 않는다.** 승인 응답을 못 받으면 승인 여부를 **모른다**.
`failed` 로 적으면 "돈은 빠졌는데 실패로 남는" 최악이 된다. `approving` 으로 두고
502 를 낸다.

**승인 후 적립이 실패하면 승인을 취소한다**(보상 거래). 취소마저 실패하면
`수동 환불 필요` 로 로그를 남긴다 — 사람이 손대야 하는 유일한 경우다.

**환불보다 크레딧 회수를 뒤에 둔다.** 크레딧을 먼저 깎고 환불이 실패하면 사용자가
손해를 본다. 반대는 회사가 손해를 보는데 로그를 보고 정리할 수 있다. 실수의 방향을
회사 쪽으로 둔다.

**자기 결제 취소는 크레딧이 그대로 남아 있을 때만 허용한다.** 회수는 잔액 0 에서
멈추므로(음수로 만들지 않는다), 가드가 없으면 다 쓰고 환불받아 공짜가 된다.
일부라도 썼으면 409 로 막고 고객센터로 보낸다.

## 지금 진행 중인 것 / 안 한 것

- **운영 키가 없다.** `NICEPAY_CLIENT_KEY`/`SECRET_KEY` 가 비어 있어 결제 라우트는
  전부 503 이다. 나머지 기능에는 영향이 없다.
- **클라이언트가 없다.** 사용자가 "백엔드 API 만" 으로 정했다. 결제창을 띄우는
  iOS/웹 코드와 `NICEPAY_RESULT_REDIRECT_URL` 은 아직이다.
- **관리자용 강제 취소 라우트가 없다.** 지금 취소는 본인 것만, 그것도 크레딧이
  온전할 때만 된다. 운영이 손으로 환불해야 하는 건은 DB 를 직접 봐야 한다.
- **크레딧 소비(차감) 경로는 여전히 없다.** `ledger.py` 는 적립·회수만 있다.
  채팅·통화가 크레딧을 쓰는 로직은 아직 이 레포에 없다.
- `credit_lot` 후입선출은 **환불 기준**이다. 소비는 선입선출·만료순이 맞지만
  소비 경로가 없어 구현하지 않았다.

## 다음 세션이 알아야 할 것

**되돌리는 법.** `uv run alembic downgrade 051_notice_config` 로 052 가 통째로
빠진다(신규 표 2개 + payment 추가 컬럼 13개). 로컬 Postgres 에서 up→down→up 왕복을
확인했다. **운영에서 되돌릴 때는 `payment` 를 먼저 덤프한다** — 승인 이력이 그
컬럼들에 들어 있고 downgrade 는 그걸 지운다.

**함정 하나: `db.add` 는 SAVEPOINT 안에서.** `async with db.begin_nested():` 는
진입할 때 autoflush 를 돈다. 밖에서 `db.add` 하면 INSERT 가 SAVEPOINT **밖에서**
터져 세션 전체가 롤백 대기 상태가 되고, 뒤이은 commit 이 전부 실패한다. 웹훅 중복
처리와 `_locked_user_credit` 두 곳이 이 패턴이다. 실제로 이것 때문에
`test_webhook_retry_does_not_grant_credits_twice` 가 깨졌었다.

**함정 둘: 마이그레이션에서 `sa.Table(...).create(checkfirst=True)` 는 외래키가
있으면 못 쓴다.** 별도 MetaData 라 `member` 를 못 찾는다(051 은 외래키가 없어
통했다). 052 는 inspector 로 존재를 확인하고 `op.create_table` 을 쓴다.

**함정 셋: 라우트 선언 순서.** `/payments/billing/*` 를 `/payments/{order_id}`
**보다 먼저** 선언해야 한다. 반대로 두면 "billing" 이 주문번호로 잡혀 빌링 라우트가
영영 안 열린다. `test_billing_routes_are_not_shadowed_by_order_id_route` 가 지킨다.

**손대면 안 되는 곳.** `signature.py` 의 서명 조립 순서는 엔드포인트마다 다르다
(승인 `tid+amount+ediDate`, 취소 `tid+ediDate` — 금액이 없다, 빌링
`orderId+bid+ediDate`). 하나로 합치려 들면 승인이 통째로 막힌다. 규격 출처는
https://github.com/nicepayments/nicepay-manual 이고
`tests/services/test_nicepay_signature.py` 가 공식을 손으로 다시 세워 지킨다.

**카드정보는 저장하지 않는다.** `billing_key` 에 남는 건 bid 와 발급사 이름·
마스킹된 번호뿐이다. 평문 카드번호·비밀번호·생년월일은 발급 요청을 만드는 동안만
메모리에 있고 로그에도 남기지 않는다. 이 규칙을 깨는 변경은 하지 않는다.

## 코드 밖에서 해야 하는 일 (아직 안 됨)

1. 사업자등록 + 통신판매업 신고 — `LEGAL_BUSINESS_REGISTRATION_NUMBER`,
   `LEGAL_MAIL_ORDER_REGISTRATION_NUMBER` 가 비어 있다. `config.commerce_missing_fields`
   가 이미 "유료 판매 전 필수" 로 잡고 있고, 나이스페이 계약 신청서에도 들어간다.
2. 나이스페이 가맹점 계약 + 카드사 심사 (수일~2주). 끝나야 운영 키가 나온다.
3. **정기결제는 별도 신청**이다. 일반결제 계약에 자동으로 붙지 않는다.
4. 가맹점관리자에 `returnUrl` 과 웹훅 URL 등록 — 서버 도메인이 먼저 정해져야 한다.
