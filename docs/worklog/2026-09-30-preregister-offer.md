# 2026-09-30 · 앱 사전신청 창과 창 전용 특가

## 무엇을 바꿨나

웹 사전신청 창이 쓰는 서버 쪽을 넣었다. 브랜치 `feat/preregister-offer`.

- migration `100_preregister_offer`: `credit_package.offer_code`, `app_preregistration`,
  특가 상품 네 줄(id 101~104), 스위치 `promo.preregister.enabled`(꺼짐)
- `GET /api/v1/credits/offers/{offer_code}`, `POST /api/v1/preregistrations`
- 결제 준비·빌링키 결제가 닫힌 창의 특가 상품을 `409 OFFER_NOT_AVAILABLE` 로 거절

웹 쪽은 frontend 레포의 같은 이름 브랜치에 있다.

- 새 신청이 들어오면 `PREREGISTER_NOTIFY_WEBHOOK_URL` 로 알린다(Discord·Slack 수신 웹훅)

- 사전신청 보너스: 휴대폰 번호로 신청하고 나중에 그 번호로 본인인증하면 무료 크레딧을 한 번 준다
  (`POST /api/v1/identity/verify` 가 지급한다)

## 왜

화면에 "이 창에서만 결제할 수 있다", "닫으면 다시 볼 수 없다"고 적는다. 적은 대로 동작해야
하므로 특가 상품을 상시 가격표에서 빼고, 창이 닫혀 있으면 결제 준비도 서버가 거절한다.

가격은 운영자가 정하는 값이다. 마이그레이션이 넣는 네 줄은 출발점이고, 스위치를 꺼 둔 채로
배포해서 운영자가 값을 확인한 뒤 켠다.

## 지금 진행 중인 것

- 배포하지 않았다. 마이그레이션은 운영 DB 스키마를 바꾼다.
- 개인정보처리방침에 사전신청 연락처 수집이 없다. 스위치를 켜기 전에 개정해야 한다.

## 다음 세션이 알아야 할 것

운영자가 가격을 고치는 법:

```sql
-- 지금 값 보기
SELECT id, paid_credit, bonus_credit, price FROM credit_package
WHERE offer_code = 'preregister' ORDER BY price;

-- 값 고치기 (화면의 크레딧 = paid_credit + bonus_credit)
UPDATE credit_package SET paid_credit = 300, bonus_credit = 30, price = 2500 WHERE id = 101;

-- 상품 하나 내리기
UPDATE credit_package SET price = 0 WHERE id = 104;

-- 창 열기 / 닫기 (30초 안에 반영된다)
UPDATE app_config SET value = 'true'  WHERE key = 'promo.preregister.enabled';
UPDATE app_config SET value = 'false' WHERE key = 'promo.preregister.enabled';

-- 사전신청 보너스 수량 (0 이면 주지 않고 화면에도 적지 않는다)
UPDATE app_config SET value = '30' WHERE key = 'promo.preregister.bonus_credits';

-- 신청자 보기
SELECT id, contact, marketing_agreed, created_at FROM app_preregistration ORDER BY id DESC;
```

- 보너스 수량 30 과 특가 가격은 구현하면서 넣은 출발값이다. 운영자가 확인한 값이 아니다.
- 보너스는 번호 하나에 한 번, 회원 한 명에 한 번이다. 게스트에게는 주지 않는다.
- 보너스 경로는 로컬에서 실제 본인인증으로 확인하지 못했다(포트원 본인인증 채널이 필요하다).
  테스트는 포트원 응답을 흉내 내어 확인했다.
- migration 100 은 배포 전이라 보너스 열을 같은 리비전에 넣었다. 어디에도 적용된 적이 없다면
  그대로 두고, 로컬 DB 에 옛 100 을 올린 적이 있으면 `alembic downgrade 099...` 뒤에 다시 올린다.
- 결제가 걸린 상품 행은 지우지 않는다. 주문 기록이 그 행을 가리킨다. 가격을 0 으로 둔다.
- 상품을 더 넣을 때는 `offer_code = 'preregister'` 로 넣는다. id 는 직접 정한다 — 기존 행을
  시드가 id 를 직접 넣어 만들었기 때문에 시퀀스가 뒤따라오지 않았을 수 있다.
- 스위치 값은 `true` 또는 `false` 만 받는다. 다른 글자를 넣으면 목록 조회가 실패한다.
- 되돌리기: `alembic downgrade 099_app_config_settings_store`. 결제가 걸린 특가 상품이 있으면
  그 행은 남고 `offer_code` 열을 지우는 단계에서 상시 상품처럼 보이게 되므로, 되돌리기 전에
  그 행의 가격을 0 으로 둔다.
- 알림을 켜려면 `.env` 레포 `dev/api-svc/.env` 에 `PREREGISTER_NOTIFY_WEBHOOK_URL` 을 넣고
  api-svc 를 재배포한다. 비어 있으면 알리지 않는다. 알림에는 연락처를 가려서 싣는다.
- 마이그레이션 테스트는 PostgreSQL 이 있어야 돈다(`MIGRATION_TEST_DATABASE_URL`). 없으면 건너뛴다.
