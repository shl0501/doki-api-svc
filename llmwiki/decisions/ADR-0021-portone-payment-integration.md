---
schema_version: "llmwiki-1.0"
id: "ADR-0021"
type: "decision"
title: "PortOne V2 as the Payment Gateway, with KCP Identity Verification"
description: "Route all payments through PortOne V2 instead of a direct PG integration, verify results by server-side lookup rather than by trusting the client, and add KCP phone identity verification on a separate channel with an optional adult gate on payment entry points"
status: "draft"
owners:
  - "TBD"
tags:
  - "decision"
  - "payment"
  - "security"
applies_to:
  - "app/services/payment"
  - "app/services/identity"
  - "app/api/routes/payments.py"
  - "app/api/routes/identity.py"
  - "app/api/routes/identity_app.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-09-09-portone-pg-migration.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-18-payment-preparation-outbox.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-07-overseas-paypal.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-13-payment-confirm-race.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-21-in-app-identity-verification.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-29-payment-prepare-single-entry.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-29-billing-charge-single-order.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-31-payment-provider-call-rename.md"
related_docs:
  - "ADR-0006-pragmatic-layered.md"
verification: "corroborated"
created_at: "2026-09-09"
updated_at: "2026-11-05"
review_after: "2027-03-09"
---
# Context

크레딧 충전에 PG 를 붙여야 한다. 직전까지는 나이스페이 API v1 을 **직접** 연동한 코드가
작업 트리에 있었고(커밋 전, 운영 키 없음, 미배포), 포트원(PortOne)을 통해 KG이니시스와
계약하는 쪽으로 방향이 바뀌었다. 본인인증(성인 확인)은 다날 휴대폰 본인인증으로 간다.

# Problem

PG 를 하나 붙이는 것으로 끝나지 않는다. 세 가지를 함께 정해야 한다.

1. PG 를 직접 연동할 것인가, 결제 게이트웨이(포트원)를 경유할 것인가.
2. "결제가 성공했다"를 무엇으로 판정할 것인가 — 클라이언트가 가져온 결과인가, 서버가
   조회한 결과인가.
3. 카드번호·본인인증 결과 같은 민감정보가 우리 서버를 지나가게 할 것인가.

# Decision Constraints

- KG이니시스 입점 심사는 결제창 호출이 구현되어 있어야 진행된다(포트원 안내, 2026-09-09).
- 다날 휴대폰 본인인증은 **테스트모드가 없다.** 계약 전에는 검증할 수 없다.
- 결제는 되돌리기 어렵다. "설정이 없으면 조용히 넘어가는" degrade 를 둘 수 없다.
- 테스트는 aiosqlite 인메모리로 외부 호출 없이 돌아야 한다(레포 규약).

# Decision

**포트원 V2 를 경유한다. 나이스페이 직연동은 걷어낸다.**

- 어댑터는 `app/services/payment/portone/` 하나로 격리한다. 주문·원장·상태기계·환불
  가드 같은 PG 무관 로직은 나이스페이 구현에서 그대로 살렸다.
- 결제 식별자(`paymentId`)는 **우리가 만든다.** `payment.order_no` 가 곧 `paymentId` 이고,
  조회·취소·웹훅이 전부 같은 키로 붙는다. PG 발급 tid 를 짝짓는 표가 필요 없다.
- 상태 어휘는 포트원 것을 그대로 쓴다(`PAID`·`FAILED`·`CANCELLED`·`PARTIAL_CANCELLED`·
  `READY`·`VIRTUAL_ACCOUNT_ISSUED`). 번역하면 조회·웹훅과 대조할 때마다 매핑표를 양쪽으로
  태워야 한다. 외부 I/O 경계를 복구하기 위한 로컬 상태는 `APPROVING`·`PREPARING`·
  `PREPARE_FAILED`·`PREPARE_CONFLICT`·`EXPIRED`다.

**성공 판정은 서버가 포트원에 물어본 값으로만 한다.**

- 클라이언트는 `POST /payments/{order_id}/complete` 를 부를 뿐이고, 본문에 무엇을 실어도
  서버는 읽지 않는다. 서버가 `GET /payments/{paymentId}` 로 상태·금액을 다시 읽는다.
- 금액은 `POST /payments/prepare` 에서 서버가 정하고 포트원에 **사전등록**한다.
  결제창이 다른 금액으로 요청하면 돈이 빠지기 전에 포트원이 거절한다.
- 웹훅 본문에도 금액이 없으므로, 서명 검증을 통과한 뒤에도 금액은 조회로 다시 읽는다.

**민감정보는 우리 서버를 지나가지 않게 한다.**

- 빌링키는 클라이언트 SDK 가 포트원에 직접 발급받고, 서버는 빌링키 문자열만 받아
  `GET /billing-keys/{key}` 로 우리 상점 것인지 확인한 뒤 표시값만 저장한다.
  요청 스키마에 카드 필드가 없다.
- 본인인증도 같다. 클라이언트는 인증 건 id 만 주고, 이름·생년월일·성인 여부는 서버가
  포트원에서 읽는다. 이름·전화번호·DI 는 저장하지 않는다.

**본인인증은 결제와 채널·설정을 분리한다.** 다날 계약이 KG이니시스보다 늦어도 결제는
열 수 있어야 한다. `PORTONE_IDENTITY_CHANNEL_KEY` 가 비면 본인인증 라우트만 503 이다.

# Decision Rationale

- 게이트웨이 경유는 PG 추가·교체 비용을 낮춘다. 실제로 이 교체에서 PG 고유 코드는
  어댑터 470줄뿐이었고 스키마는 한 컬럼도 바뀌지 않았다(`052` 마이그레이션 그대로).
- 포트원 V2 는 결제창에서 이미 승인까지 끝나 클라이언트로 돌아온다. 서버 조회는 상태를
  바꾸지 않으므로 몇 번을 다시 해도 안전하다 — 나이스페이의 "승인 요청은 보냈는데
  응답을 못 받았다"는 위험 구간이 일반 결제에서 사라진다.
- 서명 검증 코드가 크게 줄었다. 나이스페이는 엔드포인트마다 서명 조립 순서가 달라
  전용 모듈이 필요했다. 포트원은 헤더 하나이고, 서명 계산은 **웹훅 수신에만** 남는다.
- 카드번호를 아예 받지 않으면 "안전하게 다루는" 문제가 사라진다.

# Alternatives Considered

- 나이스페이 직연동 유지, 포트원은 본인인증만.
- 포트원 V1(iamport) 사용.
- 결제창 결과를 클라이언트에서 받아 서명으로 검증(나이스페이 방식 유지).

# Why Alternatives Are Not Selected Now

- 직연동 유지는 PG 를 하나 더 붙일 때마다 승인·취소·빌링·웹훅을 통째로 다시 쓰게 한다.
- V1 은 KG이니시스·다날 본인인증 모두 V2 로 지원되고, V2 가 사전등록·웹훅 서명 규격
  (Standard Webhooks)을 갖췄다.
- 클라이언트가 가져온 결과는 사용자가 고칠 수 있는 값이다. 조회로 대체할 수 있는
  검증을 굳이 서명으로 하지 않는다.

# Evidence

- 포트원 파이썬 서버 SDK 0.21.0 소스 — `Authorization: PortOne {secret}`,
  base `https://api.portone.io`, 웹훅 서명 `HMAC-SHA256("{id}.{timestamp}.{body}")`.
  공개 문서 페이지에는 access token 방식만 나와 SDK 소스를 규격 출처로 삼았다.
- `tests/routes/test_payments_api.py` 40건, `tests/routes/test_identity_api.py` 17건,
  `tests/services/test_portone_webhook_signature.py` 13건.
- 웹훅 서명 테스트는 구현 함수를 쓰지 않고 규격을 손으로 다시 세워 검증한다.

# Accepted Downsides And Technical Debt

- 빌링키 결제는 **왕복이 한 번 더 든다.** 응답에 상태·금액이 없어(`pgTxId`·`paidAt` 뿐)
  확정에 필요한 값을 조회로 따로 가져와야 한다. 결제 호출이 200 이 아니어도 조회하므로
  실패한 결제에도 왕복이 한 번 더 든다(2026-10-29 빌링키 결제 항목).
- 포트원 관리자콘솔에서 사람이 직접 환불하면 크레딧이 자동 회수되지 않는다. 자동
  회수하면 우리가 건 취소와 겹쳐 두 번 깎이므로, 지금은 에러 로그만 남기고 사람이 정리한다.
- 결제 서비스는 라우트가 아니라 **서비스 계층에서 `db.commit()`** 을 부른다. ADR-0006 의
  "커밋은 요청 경계에서" 규약과 어긋나지만, 돈이 빠지기 전에 `APPROVING` 흔적을 커밋해
  두어야 웹훅이 구제할 수 있다는 요구가 이긴다.
- 다날 본인인증 경로는 **계약 전까지 실제로 검증할 수 없다**(테스트모드 없음).

# Must Preserve

- 금액은 서버가 정하고 포트원에 사전등록한다. 클라이언트가 보낸 금액을 읽지 않는다.
- 결제 성공 판정은 `GET /payments/{paymentId}` 결과로만 한다.
- `PAID` 전이는 `orders.transition()` 의 조건부 UPDATE 로만 한다. 잠그고 읽어 상태를 비교해
  대입하는 코드를 다시 두지 않는다(2026-10-13 항목).
- 준비 단계 전이(PREPARING → READY·PREPARE_FAILED·EXPIRED, READY → EXPIRED)도
  `orders.transition()` 으로만 한다. 결제사 준비 호출은 준비 임대를 잡은 요청만 걸고,
  결과는 임대가 자기 것일 때만 적는다. worker 는 준비 호출을 걸지 않는다(2026-10-29 항목).
- 빌링키 결제는 회원 범위 `Idempotency-Key` 하나에 주문 하나이고, 결제 호출은 그 주문의 첫
  임대에서 한 번만 건다. 같은 키 재요청은 처음 결과를 낸다. 결제 호출이 200 이 아니어도
  실패로 단정하지 않고 조회 결과로 정한다. worker 는 빌링키 결제를 걸지 않고 조회만 한다
  (2026-10-29 빌링키 결제 항목).
- 보상 취소(PG 는 결제됐는데 우리가 못 받는 건)는 요청 안에서 PG 를 직접 부르지 않고
  `CANCEL_REQUESTED` + outbox 로 적는다.
- 웹훅은 **원문 바이트**로 서명을 검증한다. 파싱한 dict 를 다시 직렬화하면 100% 실패한다.
- 웹훅 서명은 라우트 의존성이 확인한다. 검증되지 않은 웹훅은 401 이고 행을 남기지 않는다.
  웹훅 시크릿이 없으면 모두 401 이다(2026-11-05 Amendment).
- 결제 요청 스키마에 카드번호 필드를 두지 않는다.
- 성인 판정은 **연 나이**(청소년보호법)로 하고, 판정 결과가 아니라 생년월일을 저장한다.
- `PORTONE_CHECKOUT_DEMO_ENABLED` 는 심사 기간에만 켠다(기본값 꺼짐).

# Reconsider When

- PG 를 더 붙이거나 해외 결제가 필요해질 때(어댑터 경계가 실제로 이득을 내는지 확인).
- 콘솔 환불이 잦아져 크레딧 회수를 자동화해야 할 때.
- 계정 중복 방지 정책이 정해져 `member_identity.ci` 에 유일 제약을 걸 때.

# Related Code And Documents

- `app/services/payment/portone/` — 어댑터(client·errors·webhook_signature).
- `app/services/payment/complete.py` — 조회로 확정하는 경로. 조회 결과 적용은 `settle_from_portone`,
  확정은 `confirm_paid` 하나.
- `app/services/payment/orders.py` — `transition()` 조건부 UPDATE 전이, 멱등 키 주문과 외부 호출 임대.
- `app/services/payment/billing.py` — 빌링키 결제 입구(멱등 키 주문·첫 임대 한 번 호출·조회 판정).
- `app/services/payment/prepare.py` — 준비 입구(임대·조건부 전이)와 기한 닫기.
- `app/services/payment/worker.py` — 기한 지난 준비 닫기·결과 모르는 빌링키 결제 조회·영수증 메일·보상 취소 outbox.
- `app/services/payment/webhook.py` — 놓친 결제의 구제 경로.
- `app/services/identity/verification.py` — 본인인증 확인과 성인 판정.
- `app/api/routes/admin_payments.py` — 관리자 강제 취소 창구.
- `alembic/versions/066_payment_pg.py`, `alembic/versions/068_member_identity.py`,
  `alembic/versions/075_payment_cancel_audit.py`.
- [ADR-0006 Pragmatic Layered](ADR-0006-pragmatic-layered.md) — 커밋 위치 편차의 근거.

# Amendments

## 2026-11-05 — 웹훅 서명은 의존성이 확인하고, 통과 못 한 통지는 행을 남기지 않는다

구조 점검 F01 14번-① 과 [ADR-0035](ADR-0035-api-svc-layering-and-usecase-rules.md) X8
(콜백은 경로별 서명을 한 의존성으로 확인한다)을 따른다. 전에는 서명이 틀리거나 시크릿이
없어도 `type`·`transactionId` 만 있으면 `payment_webhook` 에 `verified=False` 행을 쓰고
200 을 돌려줬다. `transactionId` 만 바꿔 보내면 행이 무제한으로 쌓였고 지우는 경로가 없었다.

이제 `verified_portone_webhook_body` 의존성이 원문 바이트로 서명을 확인하고, 실패하면 401 로
돌려보낸다. `handle_webhook` 은 서명을 통과한 통지만 받으므로 남기는 행은 모두
`verified=True` 다. 서명을 통과한 통지는 전처럼 무슨 일이 있어도 200 이다. 시크릿이 없으면
모두 401 이므로, 웹훅으로 확정해야 하는 환경(해외 결제 등)에는 시크릿이 있어야 한다.
`payment_webhook.verified` 칸은 남겨 둔다(지우는 것은 이 변경 밖).

## 2026-11-04 — 빌링키 등록은 `bid` 하나로 찾고, 빌링은 정책 값이 정한 나라에서만 연다

구조 점검 F02 에서 찾은 것 가운데 2026-10-29·10-30 수정에 들지 않은 둘이다. 2026-10-28 사용자
결정(F02 를 앱에 붙이기 전에 고친다, 빌링은 일단 국내만 열고 여는 나라는 정책 값으로 둔다)을
따른다. 앱은 아직 빌링 라우트를 부르지 않는다.

- 빌링키 행은 `bid` 하나에 하나다(`uq_billing_key_bid`). 지금까지 등록은 같은 회원의 살아 있는
  행만 찾아, 지웠던 키의 재등록·남의 키·같은 키 동시 등록이 유일 제약에 걸려 500 이었다. 이제
  `bid` 로만 찾고 그 행의 회원·상태로 정한다. 이 회원의 살아 있는 행이면 그 행을 낸다. 이 회원이
  지웠던 행은 포트원에 아직 살아 있을 때(우리 쪽 삭제는 포트원 삭제가 실패해도 진행한다) 같은
  행을 되살린다. 남의 행은 포트원에 묻지 않고 400 이다. 넣기는 `bid` 충돌을 무시하는
  `INSERT … ON CONFLICT DO NOTHING` 이고, 넣은 뒤 `bid` 로 다시 읽어 같은 기준으로 판정한다.
- 등록 거절은 이유와 상관없이 같은 400 문구다. 남의 카드가 등록돼 있다는 사실도 정보라서다.
- `POST /billing/keys`·`POST /billing/charge` 는 접속 국가가 `payment.billing.allowed_countries`
  (비공개, migration 181, 기본 `KR`)에 없으면 `503 PAYMENT_METHOD_UNAVAILABLE` 이다. 포트원을
  부르기 전에 끊는다. 접속 국가는 성인 판정과 같은 `current_viewer_region()` 에서 읽는다. 값은
  캐시를 거치지 않고 트랜잭션 안에서 읽으며, 행이 없거나 틀리면 닫는다.
- 회귀 테스트 `tests/routes/test_payments_api.py` 의 재등록·국가 테스트.

## 2026-10-31 — 결제사 호출 칸을 `provider_call_*` 로 네 단계에 걸쳐 바꾼다

임대와 시도 기록 칸의 `prepare_` 는 처음 쓴 곳(포트원 사전등록)의 이름이다. 지금은 PayPal 주문
생성·빌링키 결제도 같은 칸을 쓴다. 이름을 `provider_call_holder`·`provider_call_held_until`·
`provider_call_attempts`·`provider_call_last_error` 로, 설정을 `PAYMENT_PROVIDER_CALL_LEASE_SECONDS`
로 바꾼다([원문](../raw/2026-10-31-payment-provider-call-rename.md)).

API 배포는 마이그레이션을 먼저 돌리고 태스크를 차례로 바꾸므로, 옛 릴리스가 새 스키마 위에서
잠시 같이 돈다. 그래서 2026-10-29 빌링키 결제 항목의 세 단계를 네 단계로 바꾼다. 각 단계는 앞
단계가 prod 까지 배포된 뒤 병합한다.

1. migration 161 이 새 칸을 더하고 옛 값을 복사한다. 쓰기는 `orders.transition()` 이 두 이름에
   같은 값을 넣고, 다른 요청이 남긴 값을 보는 판정(`call_lease_free`·`call_lease_held_by`·
   `call_attempted`, 시도 횟수 올리기)은 옛 칸으로 한다. 설정 이름은 값이 어디에도 들어가 있지
   않아 이 단계에서 바꾼다.
2. 판정을 새 칸으로 옮기고 두 칸에 계속 쓴다. 마이그레이션이 새 칸을 옛 칸 값으로 한 번 더
   맞춘다(1단계 배포 중 옛 릴리스가 옛 칸에만 쓴 행).
3. 새 칸만 쓰고 모델에서 옛 칸을 뺀다.
4. 옛 칸을 지우는 마이그레이션.

1단계 회귀 테스트는 `tests/services/test_payment_provider_call_columns.py` 와
`tests/routes/test_payments_api.py` 의 「옛 릴리스」 두 사례다.

같은 날 사용자가 2~4단계를 한 릴리스로 합쳤다. 1단계가 dev 에 배포된 것만 보고 prod 는 기다리지
않는다. migration 162 가 새 칸을 옛 칸 값으로 한 번 더 맞추고 옛 칸을 지우며, 코드는 새 칸만
읽고 쓴다. 이 릴리스의 배포 중에는 남은 옛 태스크의 결제 조회가 실패하고, 이 창은 받아들인다.
「옛 릴리스」 테스트는 지웠고, 남은 테스트는 새 칸의 임대 잡기·풀기·막기와 162 의 옛 칸 값 이어
받기를 고정한다.

## 2026-10-29 — 빌링키 결제 한 건을 주문 한 건으로 묶고, 결과는 조회로 정한다

구조 점검(F02 ④)에서 `/billing/charge` 가 요청마다 새 주문(= 새 `paymentId`)을 만드는 것을
찾았다. 응답을 못 받은 앱이 다시 부르면 포트원에는 다른 결제로 가 두 번 청구된다. 같은 자리에서
결제 호출의 4xx 를 모두 `FAILED` 로 적어 이미 결제된 건(`ALREADY_PAID` 409)이 확정도 보상도
없이 남을 수 있었고, 포트원이 카드사 거절을 502(`PG_PROVIDER`)로 주는데 우리 클라이언트는
5xx 를 통신 실패로 읽어 거절된 결제가 `APPROVING` 으로 남았다. `APPROVING` 을 정리하는 길은
웹훅뿐이었다([원문](../raw/2026-10-29-billing-charge-single-order.md)).

바꾼 것:

- `/billing/charge` 는 `Idempotency-Key` 가 필수다(없으면 400). 주문은 회원 범위 키 하나에
  하나이고, 결제창 주문(`/prepare`)과 같은 유일 제약을 쓴다. 같은 키가 결제창 주문이거나 다른
  상품·카드면 409 다.
- 앱 규약: 사용자가 결제를 누를 때마다 키를 새로 만들고, 응답을 못 받은 재시도에만 같은 키를
  쓴다. 같은 키 재요청은 결제를 다시 걸지 않고 처음 결과를 낸다(실패도 그대로). 다시 결제하려면
  새 키다. 판매 중지·카드 삭제 확인은 새 결제를 열 때만 하므로, 결제 뒤 판매가 멈추거나 카드를
  지워도 재요청은 그 결과를 받는다.
- 결제 호출은 외부 호출 임대(2026-10-29 준비 항목과 같은 칸·같은 함수, `orders.py`)를 잡은
  요청이 주문의 첫 임대에서 한 번만 건다. 임대 중인 같은 키 요청은 409 다.
- 결제 호출이 200 이 아니어도(4xx·5xx·통신 실패) 조회로 정한다. 조회 결과 적용은 `/complete`
  와 같은 `complete.settle_from_portone` 하나다. 포트원에 기록이 없으면 4xx 응답은 그 자리에서
  `FAILED`, 통신 실패는 `APPROVING` 으로 두고 임대가 끝난 뒤 같은 키 재요청이나 worker 가 다시
  조회해 그때도 기록이 없으면 `FAILED` 로 닫는다. 같은 `paymentId` 로 결제를 다시 거는 일은 없다.
- worker 는 임대가 끝난 `APPROVING` 을 조회로만 정한다(`billing.settle_stale_charge`).
- 상태 대입(`payment.status = …`)을 없애고 모든 전이를 `orders.transition()` 으로 한다. 금액
  대조는 통화까지 보는 `matches_order` 하나다.
- migration 은 없다. 칸 이름의 `prepare_` 는 처음 쓴 곳의 이름으로 남는다. 이름을 바꾸는 일은
  별도 릴리스 단계(새 칸 추가 → 새 칸만 사용 → 옛 칸 삭제)로 한다.
- 정기결제(서버가 회차마다 거는 청구)를 들이면 회차 식별은 구독 FK·회차 칸과 회차 단위 유일
  제약으로 하고, `idempotency_key` 에 구독·회차 같은 의미를 담지 않는다. `idempotency_key` 는
  앱이 준 불투명한 키로만 쓴다.
- 회귀 테스트 `tests/routes/test_payments_api.py` 의 「빌링키 결제 한 건 = 주문 한 건」 절.

## 2026-10-29 — 준비 호출의 입구를 요청 경로 하나로 모았다

구조 점검(F01 ①)에서 worker 가 요청 경로와 같은 주문에 사전등록을 따로 걸고, 상태를 보지
않고 결과를 적는 것을 찾았다. 요청 경로가 만든 READY 가 PREPARE_FAILED 로 돌아갈 수 있었고,
그 주문으로 결제가 끝나면 확정도 보상도 일어나지 않는다. 요청 경로도 READY 가 아닌 행을
그대로 반환해 라우트가 결제창 값을 내줬다. 결제창 값은 요청 응답으로만 가므로 worker 의
재시도는 같은 키 재요청이 할 일을 미리 할 뿐이었다([원문](../raw/2026-10-29-payment-prepare-single-entry.md)).

바꾼 것:

- 결제사 준비 호출(포트원 사전등록·PayPal 주문 생성)을 다시 거는 것은 같은 멱등 키의
  재요청이다. 2026-09-18 절의 「통신 실패는 worker 가 재시도한다」를 이것으로 바꾼다.
- 요청은 준비 임대(`prepare_claim_token`·`prepare_claim_until`, `PAYMENT_PREPARE_LEASE_SECONDS`)를
  조건부 UPDATE 로 잡은 뒤에만 호출한다. 임대 중인 같은 키 요청은 409 다. 임대는 호출 제한
  시간보다 길어야 하고 부팅 검증이 막는다.
- 준비 단계 전이는 전부 `orders.transition()` 이고(임대 토큰을 함께 대조), 준비 함수는
  READY 가 아닌 주문을 반환하지 않는다.
- worker 는 아무도 다시 부르지 않은 채 기한이 지난 PREPARING 만 EXPIRED 로 닫는다.
- migration 156 이 `prepare_available_at`·`ix_payment_prepare_due` 를 지우고
  `ix_payment_preparing_expiry` 를 만든다.
- 회귀 테스트 `tests/services/test_payment_prepare_entry.py`.

## 2026-10-13 — 확정을 한 곳으로 모으고, 전이를 조건부 UPDATE 로 바꿨다

dev 에서 테스트 채널로 결제하자(채널·웹훅 시크릿을 테스트 모드로 맞춘 첫 날) 웹훅이
처음으로 서명 검증을 통과했고, `/complete` 와 **경주**가 생겼다. 웹훅이 먼저 행을 잠그고
`PAID`·적립·commit 했는데, 뒤이은 `/complete` 는 조회 전에 읽어 둔 객체를 잠금 뒤에도
그대로 썼다(세션이 `expire_on_commit=False` 라 commit 뒤에도 identity map 에 남고, 보통의
SELECT 는 이미 로드된 속성을 덮어쓰지 않는다). 가드는 READY 를 보고 통과시켰고, 적립이
유니크 제약에 걸렸고, 예외 처리기가 "적립 실패"로 오판해 **결제를 전액 취소**했다.
크레딧은 이미 들어간 채였다. 2026-09-18 변경("조회 HTTP 동안 잠금을 잡지 않는다")이
commit → 재잠금 구조를 들여올 때 생긴 틈이고, dev 웹훅이 그동안 서명 불일치로 죽어
있어 한 달간 드러나지 않았다.

바꾼 것:

- **전이는 `orders.transition()` 의 조건부 UPDATE 한 문장**(`WHERE status IN (…)`)이다.
  바뀐 행이 하나면 이긴 것이고 0 이면 다른 경로가 먼저 옮긴 것이다. 객체가 신선한지에
  기대지 않는다. `get_order(lock=True)` 도 `populate_existing` 으로 DB 값을 다시 읽는다.
- **확정 진입점은 `confirm_paid` 하나**다. `/complete`·웹훅·빌링키 결제·PayPal 이 전부
  이것을 부르고, 전이에 이긴 쪽만 적립·영수증을 만든다. 진 쪽은 아무것도 하지 않는다.
- `grant_credits` 는 같은 멱등 키가 있으면 **기존 내역을 낸다**. 멱등 연산의 두 번째
  호출은 실패가 아니다. 유니크 제약은 마지막 방벽으로만 남는다.
- **보상 취소는 outbox 로 간다.** 적립 transaction 이 실패하면 롤백 뒤 새 transaction 으로
  주문을 `CANCEL_REQUESTED`(조건부 전이 — 그 사이 다른 경로가 PAID 로 확정했으면 취소하지
  않는다)로 옮기고 `payment.compensating-cancel` 이벤트를 적는다. worker 가 PG 취소를
  걸고 `CANCELLED` 로 적는다. 취소 웹훅은 `CANCEL_REQUESTED` 를 외부 환불로 보지 않는다.
  금액 불일치도 같은 길이다(예전에는 `FAILED` + 인라인 취소).
- 회귀 테스트 `tests/services/test_payment_confirm_race.py` — 웹훅 선착·확정 선착·같은
  세션의 낡은 객체·적립 실패 보상·확정 뒤 보상 거부·멱등 적립.

`CANCEL_REQUESTED` 는 `APPROVING` 처럼 포트원에 없는 우리 상태다. 이 상태의 행은 다시
`PAID` 가 되지 않는다. 보상 취소에서 크레딧은 회수하지 않는다 — 확정 transaction 이
롤백된 뒤에만 적히므로 이 주문으로 나간 크레딧이 없고, 여기서 `revoke_credits` 를 부르면
다른 구매의 크레딧을 깎는다.

## 2026-10-07 — 해외 접속자는 PayPal 로, 현지 통화로 결제한다

Reconsider When 의 "해외 결제가 필요해질 때"가 왔다. 어댑터 경계는 그대로 이득을 냈다 —
포트원 호출 코드는 한 줄도 바뀌지 않았고, 채널 키·통화·금액만 지역에 따라 달라진다.

```text
CloudFront-Viewer-Country = KR 또는 없음   KG이니시스 카드, KRW (지금과 같다)
그 밖의 나라                               PayPal(PORTONE_PAYPAL_CHANNEL_KEY), 현지 통화
```

- 국가 판정은 `app/services/payment/region.py` 하나가 한다. 헤더가 없거나 모양이 틀리면
  KR 이다. DEBUG 에서만 `X-Debug-Country` 로 덮어쓴다.
- **금액은 통화의 최소 단위 정수다.** 포트원 V2 `totalAmount`·`amount.total`·취소 `amount`
  는 해외 통화를 ISO 4217 minor unit 으로 받는다(`@portone/browser-sdk` 0.1.9 타입 설명:
  USD 100배, JPY 1배). `payment.amount`·`cancelled_amount` 에도 같은 단위를 넣으므로 KRW
  행의 뜻은 바뀌지 않고 스키마도 그대로다. 사람이 읽는 금액은 응답에서만 계산한다.
- 확정(complete·웹훅)은 **금액과 통화가 둘 다** 주문과 같을 때만 한다. 99(USD 센트)
  주문이 99 JPY 로 결제되면 숫자는 같아도 다른 돈이다.
- 해외 prepare 는 KCP 본인인증 게이트(`PAYMENT_ADULT_REQUIRED`)를 거치지 않는다. KCP 는
  한국 번호 전용이라 해외 이용자에게는 출구가 없다. 성인 콘텐츠 접근 판정은 그대로다.
  빌링키 정기결제(`/billing/charge`)는 국내 카드 전용으로 남고 게이트도 그대로다.
- 국가→통화 표와 상품별 현지 가격은 `app_config` 의 `payment.overseas.country_currency`·
  `payment.overseas.prices` 다(ADR-0026). 지원 통화와 소수 자릿수는 코드에 고정한다 —
  운영자가 지수를 잘못 적으면 100배 틀린 금액이 결제된다.
- `PORTONE_PAYPAL_CHANNEL_KEY` 가 비면 해외 결제만 닫힌다(`payment_available=false`,
  prepare 503 `PAYMENT_METHOD_UNAVAILABLE`).

국가 헤더 위조: `CloudFront-Viewer-Country` 는 누구나 적어 보낼 수 있고, 해외로 위장하면 국내
본인인증을 건너뛴다. 막는 곳은 앱이 아니라 ALB 다 — api 규칙이 CloudFront 만 아는 비밀 헤더
`X-Origin-Verify` 를 요구하므로(infra `envs/<env>/20-platform`, dev·prod 모두, 2026-10-13) 이 앱에
닿는 요청은 전부 CloudFront 를 거친 것이고 국가 헤더는 그대로 믿는다. 2026-10-07~13 사이에는
dev ALB 가 열려 있어 앱이 `CLOUDFRONT_ORIGIN_SECRET` 으로 같은 헤더를 다시 비교했는데, ALB 가
막게 되면서 설정·비교를 걷어냈다(비밀값 소비자를 CloudFront·ALB 둘로 돌림). 공용 판정은
`region.viewer_location(request, settings)` 가 (국가, 주) 로 돌려준다. PayPal 은 결제·환불이 비동기로
끝날 수 있어 `READY` 로 남은 주문은 웹훅(`Transaction.Paid`)이 확정한다 — 해외 결제를 열려면
웹훅 시크릿이 반드시 있어야 한다.

## 2026-10-21 — 앱 본인인증을 앱 안 WebView 로 띄운다

앱의 "본인인증하기"는 외부 브라우저로 웹 `/identity-verification` 을 열었다. 브라우저에는 앱
토큰이 없어 다시 로그인해야 했고, 사용자가 처음 보는 것은 동의 체크였다. 대표 지시는 "앱 안에서
진짜 KCP 본인인증"이다([원문](../raw/2026-10-21-in-app-identity-verification.md)).

포트원 본인인증창은 브라우저 SDK 로만 뜨므로 서버가 앱 WebView 용 페이지를 내린다.

```text
GET /api/v1/identity/app-verify            동의 체크 + "휴대폰 본인인증" (토큰 없음)
    → /app-verify/consent?identityVerificationId=…   앱이 가로채 POST /members/me/consent/actions
GET /api/v1/identity/app-verify?start=<id> PortOne.requestIdentityVerification(redirectUrl=done)
    → /app-verify/done?identityVerificationId=…&code=…   앱이 가로채 POST /identity/verify
```

- **페이지는 토큰을 받지 않는다.** 동의 기록과 결과 확정은 앱이 자기 토큰으로 한다. 성인 판정은
  여전히 `/identity/verify` 가 포트원에 직접 묻는다 — 이 HTML 을 고쳐도 결과가 바뀌지 않는다.
- 인증 건 id 는 KCP 제약(영문·숫자 40자 이하)대로 `identity` + 32 hex 다. 웹과 같다.
- `identity_privacy_consent` 동의는 인증창 직전의 필수 체크 하나다. 체크는 인증이 아니다.
- 채널 키가 비면 페이지는 503 과 사람이 읽을 안내를 내리고, 닫기는 `done?code=IDENTITY_UNAVAILABLE` 로 간다.
- 앱 진입점 노출은 계속 원격 설정 `app.identity_verification` 이 정한다.

## 2026-09-19 — 본인인증 채널을 KCP 로 확정하고, 결제에 성인인증 게이트를 달았다

Open Questions 에 있던 "다날이냐 KCP 냐"를 닫는다. **NHN KCP 휴대폰 본인인증으로
간다.** 다날은 쓰지 않는다. KCP 는 방통위 지정 본인확인기관이고, 계약구비서류
심사가 완료됐다(2026-09-19 안내 수신, 희망 개시일 2026-09-18). 포트원 V2 가 PG 를
추상화하므로 코드 변경은 없다 — `PORTONE_IDENTITY_CHANNEL_KEY` 에 KCP 채널 키를
넣는 것이 전환의 전부다. 계약이 열리기 전 개발 검증은 KG이니시스 통합인증 공용
테스트 MID 채널로 할 수 있다.

본인인증을 **성인인증으로 실제로 집행하는 자리**도 이번에 생겼다. 이전까지는
인증 결과를 저장만 했고(web 클라이언트는 `IDENTITY_VERIFICATION_REQUIRED` 에러
코드를 처리할 준비까지 해 두었다), 서버 어디에도 그 코드를 내보내는 곳이 없었다.

```text
PAYMENT_ADULT_REQUIRED=false (기본)   지금과 같다. 게이트 없음
PAYMENT_ADULT_REQUIRED=true           /payments/prepare 와 /payments/billing/charge 가
                                      인증된 성인(연 나이 19 이상)만 통과시킨다
```

거절은 둘로 갈린다. 클라이언트의 다음 행동이 다르기 때문이다.

    IDENTITY_VERIFICATION_REQUIRED   인증 전 → 인증 화면으로 안내한다
    ADULT_REQUIRED                   인증했지만 미성년 → 안내할 곳이 없다

카드 등록·조회·삭제와 이미 만든 주문의 complete·cancel 은 막지 않는다 — 게이트는
새 돈이 나가는 진입점에만 선다. 게이트만 켜고 본인인증 채널이 비어 있으면 모든
결제가 출구 없이 막히므로, 그 조합은 부팅에서 거절한다(config 검증).

## 2026-09-18 — 사전등록 복구와 결제 완료 outbox를 추가했다

DB commit과 PortOne 사전등록은 하나의 ACID transaction이 아니다. 주문을 먼저
`PREPARING`으로 커밋하고, 회원 범위 `Idempotency-Key`로 중복 요청을 같은 주문에
수렴시킨다. 외부 호출 중에는 DB transaction이나 row lock을 잡지 않으며, 성공을
확인한 뒤에만 `READY`로 바꿔 결제창 값을 반환한다. 통신 실패는 due time과 lease가
있는 worker가 재시도하고, 30분 기한이 지난 미완료 준비는 `EXPIRED`가 된다.

결제 확정 시 `payment=PAID`, 크레딧 지급, `payment.receipt.email` outbox 생성을 같은
DB transaction에 둔다. worker는 `FOR UPDATE SKIP LOCKED`와 만료 lease로 outbox를
claim하고, 메일 공급자의 수락 응답 뒤에만 `SENT`로 표시한다. 현재 공급자는 AWS SES
v2이며 `PAYMENT_EMAIL_FROM`이 비어 있으면 성공한 척 버리지 않고 `PENDING`으로 남긴다.

SES는 이 호출에 애플리케이션 idempotency key를 받지 않는다. 따라서 전송 성공 뒤
`SENT` commit 전에 프로세스가 죽는 좁은 구간에는 중복 메일이 갈 수 있다. 돈과
크레딧은 payment row lock과 원장 제약으로 멱등하지만 메일 전달은 at-least-once다.

## 2026-09-10 — 관리자 강제 취소 창구를 열었다

미결로 두었던 둘 중 하나를 닫는다. 회원 취소의 가드(본인 것만·크레딧이 온전할 때만)는
그대로 두고, 그 바깥의 일(웹훅 유실·고객센터 환불·카드사 이의제기)을 위한 창구를
따로 뒀다. **권한을 넓히려는 것이 아니라, 지금 DB 를 직접 만져 처리하던 일이 흔적을
남기게 하려는 것**이다.

```http
POST /api/v1/admin/payments/{order_id}/cancel
X-Admin-Token: <ADMIN_API_TOKEN>

{ "reason": "웹훅 유실 보상", "actor": "ops:sanghyeon", "cancel_amount": 1100 }
```

`payment.cancel_reason`·`payment.cancelled_by` 를 070 으로 더했다. `cancelled_by` 가
NULL 인지 아닌지가 "가드를 통과한 취소"와 "가드를 넘긴 취소"를 가른다.

받아들인 빚: 관리자 계정 체계가 없어 **공유 토큰**이고, `actor` 는 호출자가 적은
문자열이라 증명이 아니라 실마리다. `ADMIN_API_TOKEN` 이 비면 창구가 닫힌다(401) —
설정을 안 했을 때 열려 있는 사고만은 막는다.

## 2026-09-11 — 정기결제 채널을 단건과 분리했다

일반결제와 정기결제는 **계약이 따로 돈다.** 정기결제는 카드사 심사가 더 붙어 늦게
열리고, 실제로 포트원 콘솔에서도 별개 건으로 진행된다(일반결제 "입점 심사중",
정기결제 "PG사 접수 완료"). 그래서 **단건은 되는데 정기는 아직**인 구간이 생긴다.

채널 키를 하나만 두면 그 구간에서 카드 등록 창이 단건 채널로 열려 거절당한다.
사용자에게는 원인 없는 "카드 등록이 중단되었습니다" 로만 보인다.

`PORTONE_BILLING_CHANNEL_KEY` 를 나눴다. 본인인증 채널과 같은 모양이다.

    비면  빌링키 발급·정기결제 청구만 503, 단건 결제는 그대로 열린다
    차면  빌링키 발급과 빌링키 결제가 이 채널로 간다

한 채널이 둘을 덮는 환경에서도 **같은 값을 적어 두게 했다.** 폴백을 두면 설정만
보고는 정기결제가 열려 있는지 알 수 없고, 계약이 갈린 순간을 조용히 지나친다.

조회와 삭제는 막지 않는다 — 정기결제를 닫았다고 이미 등록한 카드를 못 빼면 안 된다.

# Open Questions

- `member_identity.ci` 에 유일 제약을 걸어 계정 중복을 막을 것인가(제품 정책).
