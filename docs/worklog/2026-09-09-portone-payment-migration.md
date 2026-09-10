# 나이스페이 직연동 → 포트원(PortOne) V2 전면 이전 + 다날 본인인증

## 무엇을 바꿨나

결제를 포트원 V2 경유로 갈아끼웠다. 나이스페이 어댑터는 삭제했다.
커밋 해시: (아직 커밋 전 — 작업 트리 상태)

- `app/services/payment/portone/` 신설 — client·errors·webhook_signature
- `app/services/payment/nicepay/` **삭제**, `approve.py` → `complete.py` 로 대체
- `app/services/identity/` 신설 — 다날 휴대폰 본인인증 확인·성인 판정
- `app/api/routes/identity.py`·`app/api/routes/checkout.py` 신설
- `app/models/member/member_identity.py` 신설 (`054_member_identity`)
- `052_nicepay_payment` → `052_payment_pg` 로 **리비전 개명**(053 의 down_revision 동반 수정)
- 설정 `NICEPAY_*` → `PORTONE_*`, `app.state.nicepay_http` → `portone_http`

## 왜

포트원 CS 안내(2026-09-09): KG이니시스 입점 심사는 결제창 호출이 구현돼 있어야
진행된다. 사용자가 "결제 전면 이전 + 다날 본인인증"으로 방향을 정했다.

판단이 갈렸던 자리만 적는다. 나머지 근거는 `llmwiki/decisions/ADR-0017` 에 있다.

**나이스페이 코드를 통째로 지우지 않았다.** PG 에 묶인 건 어댑터 470줄뿐이었고,
주문·원장·상태기계·환불 가드·웹훅 구제는 PG 와 무관하다. 지우고 다시 쓰면
`2026-09-05-nicepay-payment.md` 에 적힌 함정을 처음부터 다시 밟는다. 실제로 **스키마는
한 컬럼도 바뀌지 않았다**(`result_code` 를 10→50자로 넓힌 것 하나 빼고).

**규격 출처를 공개 문서가 아니라 SDK 소스로 삼았다.** 포트원 문서 페이지에는 access
token 방식만 나오는데, 실제 API 는 `Authorization: PortOne {secret}` 을 받는다.
파이썬 서버 SDK 0.21.0 을 받아 소스에서 확인했다. 문서를 믿고 짰으면 전부 401 이었다.

**성공 판정을 서명 검증에서 서버 조회로 바꿨다.** 나이스페이는 결제창이 우리 서버로
POST 한 폼의 서명을 검증해야 했다. 포트원은 클라이언트가 보내온 값을 **아예 쓰지 않고**
`GET /payments/{paymentId}` 로 다시 읽는다. 조회는 상태를 바꾸지 않아 몇 번을 다시
해도 안전하고, 그래서 일반 결제에서 "승인했는지 모르는" 구간이 사라졌다.

**카드번호를 받는 필드를 없앴다.** V2 는 클라이언트 SDK 가 포트원에 직접 카드를 넘기고
빌링키만 돌려받는다. 서버는 빌링키 문자열만 받는다. 평문 PAN 이 우리 프로세스를
지나가지 않는다.

**성인 판정은 만 나이가 아니라 연 나이다.** 청소년보호법 기준(그 해 1월 1일에 만 19세가
되는 사람은 청소년이 아니다). 판정 결과를 저장하지 않고 생년월일만 남겨, 기준이 바뀌면
다시 계산할 수 있게 했다.

## 지금 진행 중인 것 / 안 한 것

- **운영 키가 없다.** `PORTONE_API_SECRET` 이 비어 있어 결제 라우트는 전부 503 이다.
- **다날 본인인증은 검증 불가.** 다날은 테스트모드를 제공하지 않는다. 계약하고
  실상점 정보를 받기 전까지 `/api/v1/identity/*` 는 코드만 있고 실제로 통과시킬 수 없다.
- **iOS 앱 결제 화면은 손대지 않았다.** 사용자 몫이다. 심사용 웹 페이지만 만들었다.
- **관리자용 강제 취소 라우트가 없다.** 취소는 여전히 본인 것만, 크레딧이 온전할 때만.
- **크레딧 소비(차감) 경로는 여전히 없다.** `ledger.py` 는 적립·회수만 있다.
- **콘솔 환불은 자동 회수하지 않는다.** 에러 로그만 남긴다(겹쳐서 두 번 깎일 위험).

## 다음 세션이 알아야 할 것

**되돌리는 법.** `uv run alembic downgrade 053_consent_source_android` 로 054(본인인증
표)가 빠진다. 052 까지 되돌리려면 `downgrade 051_notice_config` 인데, **운영에서는
`payment` 를 먼저 덤프한다** — 결제 이력이 그 컬럼들에 들어 있다.

**052 의 리비전 id 를 바꿨다.** `052_nicepay_payment` → `052_payment_pg`. 052 가 적용된
DB 가 없어서 안전했다(커밋 전이라 배포된 적이 없고, 053 은 아직 아무 데도 안 올라갔다).
**만약 어딘가에 052 가 이미 적용돼 있다면** `alembic_version` 을 손으로 고쳐야 한다.

**함정 하나: 웹훅 본문은 반드시 원문 바이트로 검증한다.** `await request.json()` 으로
파싱한 뒤 다시 `json.dumps` 하면 공백·키 순서·유니코드 이스케이프가 달라져 서명이
**100% 어긋난다**. 라우트가 `await request.body()` 를 그대로 서비스로 넘긴다.

**함정 둘: 웹훅 시크릿은 base64 다.** `whsec_` 를 떼고 디코드한 **바이트**가 HMAC 키다.
문자열을 그대로 키로 쓰면 언제나 실패한다.

**함정 셋: 포트원 `amount` 는 객체다.** `{"total": …, "cancelled": …}` 형태라
나이스페이처럼 `int(payload["amount"])` 를 쓰면 TypeError 다. `payment_total()` 을 쓴다.

**함정 넷: 빌링키 결제 응답에는 상태도 금액도 없다.** `{"payment": {"pgTxId","paidAt"}}`
뿐이고 실패는 4xx 로 온다. 그래서 200 을 받은 뒤 `get_payment` 으로 한 번 더 조회한다.
왕복이 아깝다고 이 조회를 빼면 확정에 필요한 transactionId·금액·영수증이 없다.

**함정 다섯: 라우트 선언 순서.** `/payments/billing/*` 과 `/payments/portone/webhook` 을
`/payments/{order_id}` **보다 먼저** 선언해야 한다. 반대면 "billing"·"portone" 이
주문번호로 잡힌다. 테스트 둘이 지킨다.

**손대면 안 되는 곳.** `complete.py` 에서 클라이언트 입력을 읽지 않는 것, 웹훅에서
검증 실패 시 적립하지 않는 것, 스키마에 카드 필드를 두지 않는 것. 셋 다 테스트가 지킨다.

**테스트 모드는 도메인이 아니라 채널로 가른다.** 나이스페이는 샌드박스 호스트가
따로 있었지만 포트원은 운영·테스트가 같은 `api.portone.io` 다. `PORTONE_CHANNEL_KEY` 를
테스트 채널 키로 바꾸는 것이 곧 테스트 모드다. base_url 로 판정하려 들면 안 된다.

## 검증한 것 / 못 한 것

- `uv run pytest` — 623 passed, 10 skipped, 실패 0.
- 모델 ↔ 마이그레이션 컬럼·인덱스 대조 일치(054), `result_code` 길이 일치(052).
- **마이그레이션 Postgres 왕복은 못 했다.** 로컬 Postgres 도 Docker 도 떠 있지 않고,
  마이그레이션 체인은 006 부터 SQLite 를 지원하지 않는다(`ALTER of constraints`).
  운영 반영 전에 `uv run alembic upgrade head` → `downgrade 051_notice_config` →
  `upgrade head` 를 Postgres 에서 한 번 돌려야 한다.
- `python scripts/llmwiki validate` — 내가 쓴 문서는 통과. **기존 오류가 하나 남아 있다**:
  `llmwiki/raw/2026-07-15-chat-v1-1-bubble-split-task-1.md` 가 레포에 없는
  `.superpowers/sdd/task-1-brief.md` 를 가리킨다. 내 변경과 무관해 손대지 않았다.

## 코드 밖에서 해야 하는 일 (아직 안 됨)

1. 포트원 관리자콘솔에서 **테스트 연동 채널 추가**(KG이니시스) — 이게 돼야 심사가 열린다.
2. `PORTONE_API_SECRET`·`PORTONE_STORE_ID`·`PORTONE_CHANNEL_KEY` 채우기.
3. 콘솔에 **웹훅 URL 등록** → 발급되는 `whsec_...` 를 `PORTONE_WEBHOOK_SECRET` 에.
   웹훅 없이 운영하면 결제 결과를 놓친 건을 구제할 방법이 없다.
4. 심사 기간에만 `PORTONE_CHECKOUT_DEMO_ENABLED=true` 로 `/checkout` 열기. 끝나면 끈다.
5. 다날 휴대폰 본인인증 **계약** → `PORTONE_IDENTITY_CHANNEL_KEY`. 테스트모드가 없다.
6. 사업자등록 + 통신판매업 신고 — `LEGAL_BUSINESS_REGISTRATION_NUMBER`,
   `LEGAL_MAIL_ORDER_REGISTRATION_NUMBER` 가 여전히 비어 있다.
