# 2026-10-07 해외 접속자 PayPal 결제

## 무엇을 바꿨나

접속 국가(`CloudFront-Viewer-Country`)로 결제수단을 나눴다. KR(또는 헤더 없음)은 KG이니시스 카드·KRW 그대로, 그 밖은 포트원 V2 를 거친 PayPal·현지 통화. 커밋: 이 문서와 같은 커밋(`feat(payments): 해외 접속자는 PayPal 로 현지 통화 결제한다`, 브랜치 `feat/overseas-paypal`).

- `app/services/payment/region.py` — 국가 판정, 지역·가격표, 최소 단위 변환
- `app_config` 키 둘(migration `118_overseas_paypal_pricing`): `payment.overseas.country_currency`, `payment.overseas.prices`
- 환경변수 `PORTONE_PAYPAL_CHANNEL_KEY`(비면 해외 결제만 닫힘)
- `GET /credits/packages`·`/credits/offers/{code}`: 최상위 `country`·`payment_method`·`payment_available`, 항목 `price`(표시 금액)·`currency`
- `POST /payments/prepare`: `total_amount`(표시 금액)·`portone_total_amount`(최소 단위 정수)·`country`·`payment_method`·`pay_method`·`ui_type`. 해외는 `channel_key` 에 PayPal 채널
- complete·웹훅: 금액과 **통화**가 둘 다 주문과 같아야 확정
- 법률 문서: `payment_third_party` v3, `payment_privacy_consent` v4(4개 언어, 재동의 없음), `data/seed/terms/` 동결

## 왜

- 금액 단위: 포트원 V2 는 해외 통화를 ISO 4217 최소 단위 정수로 받는다(`@portone/browser-sdk` 0.1.9 `totalAmount` 설명: USD 100배, JPY 1배. REST OpenAPI 도 int64). 그래서 `payment.amount` 에 최소 단위 정수를 넣었다. KRW 는 원 = 최소 단위라 기존 행 뜻이 같고 스키마 변경이 없다.
- 통화 지수는 코드에 고정했다. 운영자가 설정에서 지수를 틀리면 100배 틀린 금액이 결제된다. 가격은 `"0.99"` 문자열로만 받는다(float 오차).
- 해외 prepare 는 KCP 본인인증을 요구하지 않는다(사용자 결정, KCP 는 한국 번호 전용). 빌링키 정기결제는 국내 전용이라 그대로.
- 웹(frontend #83)과 필드 이름을 맞췄다: `total_amount` 는 표시 금액, `portone_total_amount` 가 SDK 에 넘길 값. KRW 에서는 둘이 같다.

## 지금 진행 중인 것

- 포트원 콘솔 PayPal 채널 연결과 `PORTONE_PAYPAL_CHANNEL_KEY` 설정(사람이 한다). 키가 비어 있는 동안 해외 이용자는 `payment_available=false`.
- PayPal 계약 주체(PayPal Pte. Ltd. 등)를 확인하지 못해 약관에 "PayPal" 로만 적었다. 확인되면 문서 버전을 올려 고친다.
- 웹 PR(frontend #83)이 `loadPaymentUI`(uiType `PAYPAL_SPB`)로 PayPal 버튼을 그린다.

## 다음 세션이 알아야 할 것

- 마이그레이션 번호 118 을 썼다. 다른 브랜치가 118 을 먼저 머지하면 `down_revision` 을 이어 붙여야 한다(`tests/migrations/test_clean_rollout_chain.py` 도 함께).
- PayPal 은 결제·환불이 비동기로 끝날 수 있다. complete 가 `READY` 로 남기면 웹훅이 확정한다 — 해외 결제를 열 환경에는 `PORTONE_WEBHOOK_SECRET` 이 반드시 있어야 한다.
- 국가 헤더는 ALB 로 직접 오는 요청에서 위조될 수 있다. 그래서 `X-Origin-Verify` 가 `CLOUDFRONT_ORIGIN_SECRET` 과 같을 때만 믿는다. **비밀이 비어 있으면 전부 KR** 이다 — infra 의 CloudFront origin custom_header 와 같은 값을 넣어야 해외 판정이 켜진다. 다른 모듈은 `region.viewer_location(request, settings)` 로 (국가, 주)를 받는다.
- 가격 바꾸기: `app_config` 의 `payment.overseas.prices` 행만 고치면 된다(30초 캐시, 주문 생성은 트랜잭션 안에서 바로 읽는다). 새 통화를 열려면 `region.MINOR_UNIT_EXPONENT` 에 먼저 더해야 한다(코드 변경).
- 되돌리기: `PORTONE_PAYPAL_CHANNEL_KEY` 를 비우면 해외 결제만 닫힌다. 코드까지 되돌리면 migration 118 downgrade 로 두 행이 지워진다.
