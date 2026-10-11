---
schema_version: "llmwiki-1.0"
id: "DOMAIN-CREDIT-COMMERCE-001"
type: "domain"
title: "Credit Commerce Domain"
description: "Operational invariants for credit lots, product purchase, paid-content entitlement, expiry, and refund"
status: "draft"
owners:
  - "TBD"
tags:
  - "domain"
  - "credit"
  - "commerce"
applies_to:
  - "app/services/credit"
  - "app/models/credit"
  - "app/api/routes/products.py"
  - "app/api/routes/shorts.py"
  - "app/api/routes/characters.py"
  - "app/services/web_free.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-09-18-credit-commerce-and-free-credit.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-25-special-clip-purchase-access.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-30-preregister-offer.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-02-paid-credit-expiry.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-07-store-in-app-purchase.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-07-overseas-free.md"
related_docs:
  - "../decisions/ADR-0022-credit-commerce.md"
  - "../decisions/ADR-0031-store-in-app-purchase.md"
verification: "corroborated"
created_at: "2026-09-18"
updated_at: "2026-10-07"
review_after: "2027-03-18"
---
# Credit Commerce Domain

## Sources Of Truth

- 현재 표시 잔액: `user_credit` 캐시.
- 실제 잔여 출처·만료: `credit_lot`.
- 사건별 증감: `credit_history`.
- 사건↔lot 연결: `credit_lot_movement`.
- 판매 가격·활성 상태: `product`.
- 구매 당시 계약: `member_product_purchase` snapshot.
- paid 쇼츠 재생 권한: revoked되지 않은 `member_shorts_entitlement`.
- paid 특별행동 영구 재생 권한: `member_special_clip_entitlement`.

`user_credit.total_credit = paid_credit + free_credit`이고 모든 잔액은 0 이상이어야 한다.
wallet과 lot이 어긋나면 구매를 중단한다. 한쪽을 조용히 정답으로 채택하지 않는다.

## Purchase Contract

`POST /api/v1/products/{product_id}/purchase`는 Bearer 인증과 8~64자
`Idempotency-Key`를 요구한다. 본문은 `expected_credit_price`,
`expected_price_version`뿐이다. 성공하면 구매 id, 실제 유/무료 소비량, 남은 잔액,
해금된 쇼츠 id를 반환한다.

- 402 `INSUFFICIENT_CREDIT`: 만료 반영 뒤 잔액 부족.
- 404 `PRODUCT_NOT_FOUND`: 상품 없음.
- 409 `PRICE_CHANGED`: 화면 가격/버전이 서버와 다름.
- 409 `PRODUCT_NOT_AVAILABLE`: 비활성 또는 판매 기간 밖.
- 409 `IDEMPOTENCY_KEY_REUSED`: 같은 키를 다른 상품에 사용.
- 409 `ALREADY_OWNED`/`PARTIALLY_OWNED`: 중복 또는 bundle 부분 소유.

같은 키·같은 상품 재요청은 기존 구매를 반환하며 잔액을 다시 차감하지 않는다.

`POST /api/v1/characters/{character_id}/special-clips/{asset_ref}/purchase`도 Bearer 인증과
8~64자 `Idempotency-Key`를 요구한다. `asset_ref`는 `clip:{id}` 또는 `action:{id}`이고,
본문의 `expected_credit_price`는 stale UI 탐지값이다. 실제 가격은
`app_config.price.call_action_cost`(초기값 10)이고 행이 없거나 값이 1 미만이면
`409 SPECIAL_CLIP_PRICE_UNAVAILABLE`로 거절하며(ADR-0026) 한 transaction에서 lot 소비, history,
구매 snapshot 성격의 entitlement를 함께 만든다. 같은 회원·같은 영상은 영구 해금되며 재시도나
재구매로 다시 차감하지 않는다.

`POST /api/v1/characters/{character_id}/photos/{photo_id}/unlock`은 유료 채팅 사진을 크레딧으로
해금한다. 같은 얼개다. Bearer 인증과 8~64자 `Idempotency-Key`를 요구하고 본문의
`expected_credit_price`로 화면의 가격이 옛 것인지 확인한다. 가격은 사진마다 다르며
`character_photo.unlock_cost`가 갖는다. 한 transaction에서 lot 소비, history, `member_photo_unlock`
행을 함께 만들고 그 행이 history를 가리킨다.

- 402 `INSUFFICIENT_CREDIT`: 잔액 부족. 해금 기록을 남기지 않는다.
- 404 `PHOTO_NOT_FOUND`: 사진이 없거나 다른 캐릭터의 사진이다.
- 409 `PRICE_CHANGED`: 기대 가격과 실제 가격이 다르다.
- 409 `PHOTO_PRICE_UNAVAILABLE`: 유료로 표시됐는데 가격이 없다. 공짜로 풀지 않는다.
- 409 `IDEMPOTENCY_KEY_REUSED`: 같은 키가 다른 사진의 해금에 이미 쓰였다.

이미 푼 사진은 어떤 키로 다시 요청해도 차감 없이 돌려준다(`(member_id, character_photo_id)` 유일
제약). 무료 사진은 차감도 기록도 없이 URL만 돌려준다. 2026-09-29 이전에는 이 경로가 해금 기록만
남기고 크레딧을 빼지 않았다.

## Credit Packages And Offer Windows

현금으로 사는 크레딧 상품은 `credit_package` 한 표에 있다. `offer_code` 가 비어 있으면 상시
상품이고, 값이 있으면 그 이름의 특가 창에서만 판다.

- `GET /api/v1/credits/packages` 는 상시 상품만 낸다. 특가 상품은 섞이지 않는다.
- `GET /api/v1/credits/offers/{offer_code}` 는 그 창의 상품을 싼 것부터 낸다. 창이 닫혀 있으면
  빈 목록이고, 모르는 이름은 404 다.
- 두 목록 모두 가격이 0 이하이거나 유료 크레딧이 없는 행은 내지 않는다.
- 결제 준비(`POST /api/v1/payments/prepare`)와 빌링키 결제는 특가 상품의 창이 닫혀 있으면
  `409 OFFER_NOT_AVAILABLE` 로 거절하고 주문을 만들지 않는다. 화면에서 감추는 것만으로는 상품
  번호를 아는 요청을 막지 못한다. 이 확인은 트랜잭션 안에서 스위치를 직접 읽는다.

지금 있는 창은 `preregister` 하나다. 스위치는 `app_config.promo.preregister.enabled`
(`true`/`false`)이고 사전신청 접수(`POST /api/v1/preregistrations`)도 같은 스위치를 본다.
migration 100 은 상품 네 줄(id 101~104), 꺼진 스위치, 보너스 수량(30)을 넣는다.

운영자는 `credit_package` 의 `paid_credit`·`bonus_credit`·`price` 를 직접 고친다. 화면에 보이는
크레딧은 `paid_credit + bonus_credit` 이다. 상품 하나를 내리려면 가격을 0 으로 둔다. 이미 결제가
걸린 행은 지우지 않는다 — 주문 기록이 그 행을 가리킨다.

사전신청은 로그인 없이 받는다. 연락처는 적은 글 그대로 `app_preregistration.contact` 에 두고
이메일인지 전화번호인지 가르지 않는다. 개인정보 수집·이용 동의 없이는 받지 않으며, 같은 연락처를
다시 적으면 한 줄만 남긴다.

사전신청 보너스는 `app_config.promo.preregister.bonus_credits` 만큼의 무료 크레딧이다. 0 이면
주지 않는다. 조건은 둘이다 — 사전신청 때 **휴대폰 번호**를 적었고, 나중에 **그 번호로 본인인증**을
마쳤다.

- 신청할 때는 주지 않는다. 번호만 적어 받게 하면 남의 번호를 적어 남의 보너스를 가져간다.
  본인인증이 그 번호의 주인임을 통신사가 확인해 준다.
- 신청의 연락처가 국내 휴대폰 번호면 숫자만 `app_preregistration.contact_phone` 에 둔다.
  `+82` 로 적어도 같은 번호로 본다. 이메일로 신청하면 보너스가 없다.
- `POST /api/v1/identity/verify` 가 성공하면 포트원 응답의 `verifiedCustomer.phoneNumber` 를 잠깐
  읽어 맞는 신청을 찾는다. 번호는 저장하지 않는다(`member_identity` 는 번호를 두지 않는다).
  응답의 `preregister_bonus_credits` 가 이번에 준 수량이다.
- 번호 하나에 한 번, 회원 한 명에 한 번. `app_preregistration.bonus_member_id` 의 유일 제약과
  `credit_history` 의 `(member_id, idempotency_key)` 유일 제약이 DB 에서 막는다.
- 보너스를 줄 수 없어도 본인인증은 성공한다. 게스트에게는 주지 않는다.
- 이미 본인인증한 회원이 나중에 신청하면 다시 인증해야 받는다(재인증도 같은 경로를 탄다).
- 원장에는 `transaction_type` `보너스`, `reference_type` `preregistration` 으로 남는다.

새 신청이 저장되면 `PREREGISTER_NOTIFY_WEBHOOK_URL`(Discord 또는 Slack 수신 웹훅)로 운영자에게
알린다. 응답을 보낸 뒤에 보내고 실패해도 신청에는 영향이 없다. 알림에는 연락처를 가려서 싣는다 —
채널은 회사 밖의 서비스이고 거기 남은 글은 지울 수 없다. 같은 연락처의 재신청은 알리지 않는다.

## Overseas Free Access

**앱(iOS·Android·헤더 없음)에만 해당한다.** 웹(`X-Client-Platform: web`)은 이 스위치를 타지 않고
아래 [Web Free Rules](#web-free-rules)를 따른다 — 웹이면 `viewer_pays_nothing()` 은 언제나 거짓이다.

해외(KR 아님) 접속자는 크레딧이 드는 모든 것을 무료로 쓴다(초반 마케팅). 스위치는
`app_config.pricing.overseas_free`(비공개, migration 121 이 true 로 넣는다)이고, 판정은
`app/services/pricing.py` 의 `viewer_pays_nothing()` 하나다 — 접속 지역(`current_viewer_region()`)이
해외이고 스위치가 켜졌을 때만 참이다. 행이 없거나 값이 틀리면 유료로 본다.

- 무료가 되는 것은 크레딧·가격뿐이다. 관계 조건(여자친구 단계)·성인 게이트는 그대로 본다.
- **기록을 남기지 않는다.** 구매(`member_product_purchase`)·쇼츠 권한·특별행동 소장·사진 해금 행을
  만들지 않고 차감도 하지 않는다. 읽는 쪽(`member_shorts_entitlements`,
  `member_special_clip_entitlements`, 사진 잠금 계산)이 "권한 있음"으로 볼 뿐이다. 그래서 스위치를
  끄거나 KR 에서 접속하면 다시 잠긴다.
- 목록 응답의 가격(`unlock_cost`·`credit_price`)은 유료 항목에 0 으로 나간다.
- 구매 라우트는 무료면 성공으로 답한다: 상품은 `purchase_id=0`·`status="free"`, 특별행동은
  `entitlement_id=0`(0 = 기록 없는 무료. 앱이 비선택 정수로 디코딩해 null 을 쓰지 않는다), 사진은 `spent_credit=0`.
- `GET /api/v1/credits/packages`(와 특가 목록)는 최상위에 `free_access` 를 싣는다. true 면
  `payment_available=false` 이고 화면은 충전·가격·결제 진입점을 숨긴다. 앱 요청에도 같은 값이다.
  결제 라우트(PayPal·인앱결제) 자체는 막지 않는다.
- 국가 판정은 CloudFront 비밀 헤더가 맞을 때만 해외다. 헤더 위조로는 무료가 되지 않지만,
  VPN 으로 해외 접속처럼 보이면 무료가 된다.
- 끄기: `UPDATE app_config SET value = 'false' WHERE key = 'pricing.overseas_free';`
  (설정 캐시 30초 뒤 반영).

## Web Free Rules

웹은 국내·해외 구분 없이 기능별로 돈을 받거나 받지 않는다. 판정은 `app/services/web_free.py` 이고,
언제나 `client_is_web()` 이 먼저다 — 앱 동작은 바뀌지 않는다.

- 돈을 받는다: 유료 숏츠·"너에게만" 글(숏츠 상품 구매), 분류가 `private` 인 특별행동
  (`resolve_action_category(...) == "private"`).
- 돈을 받지 않는다: 채팅 사진 해금(`access_tier=paid`), `private` 가 아닌 유료 특별행동.
- **무료라도 행을 남긴다.** 해외 무료와 다르다. 사진은 `member_photo_unlock`(`spent_credit=0`,
  `credit_history_id` NULL), 특별행동은 `member_special_clip_entitlement`(`credit_price=0`,
  `credit_history_id` NULL — migration 124 가 NULL 과 가격 0 을 허락했다). 원장(`credit_history`)은
  쓰지 않는다. 한 번 연 것은 다음 접속에도 열려 있고, 하루 상한이 이 행을 센다.
- 목록은 잠금을 그대로 두고 가격만 0 으로 낸다(사진 `unlock_cost`, 특별행동 `credit_price`).
  해금·구매 요청도 `expected_credit_price: 0` 이어야 하고, 옛 가격을 보내면 `409 PRICE_CHANGED`
  (`credit_price: 0`)다.
- "너에게만" 글은 웹에서 여자친구 단계를 묻지 않는다 — 구매(쇼츠 권한) 하나로 열린다.
- 웹 전체 숏츠 피드(`GET /api/v1/shorts`, `character_id` 없음)는 유료 편(`access_tier=paid`)을 무료 편
  3~4개마다 하나씩 끼운다(`app/services/shorts/interleave.py`). 두 흐름을 따로 정렬해 읽고, 간격은
  회원·한국 날짜 시드로 정하며 시드와 두 흐름의 위치를 커서(`{"m": 1, ...}`)에 싣는다. 무료가 끝나면
  남은 유료를 끝에 붙인다. 앱과 캐릭터별 목록은 예전 순서(`sort_order DESC, id DESC`) 그대로다.
- 웹은 통화 밖 글 채팅을 받지 않는다: `messages:stream`·옛 `/messages` 가 진행 중인 통화가 없으면
  `403 {"code": "TEXT_CHAT_DISABLED"}`. 통화 중 입력한 글은 받는다. 오프닝(`opening:stream`)은 막지 않는다.
- 회원별 하루 상한(한국 자정 기준, `app_config` 공개 행, migration 124):

| key | 기본값 | 세는 것 | 넘으면 |
|---|---|---|---|
| `web.daily_free_photo_unlocks` | 30 | 오늘 `spent_credit=0` 사진 해금 행 | `429 {"code": "DAILY_FREE_UNLOCK_LIMIT_REACHED", "kind": "photo", "limit", "used"}` |
| `web.daily_free_special_clips` | 30 | 오늘 `credit_price=0` 특별행동 소장 행 | `429 {"code": "DAILY_FREE_UNLOCK_LIMIT_REACHED", "kind": "special_clip", "limit", "used"}` |
| `web.daily_call_replies` | 100 | 오늘 `chat_stream_turn`(message, 실패 아님, `video_chatting_id` 있음) | `429 {"code": "DAILY_REPLY_LIMIT_REACHED", "limit", "used"}` |

- 상한 행이 없거나 값이 틀리면 `503 {"code": "DAILY_LIMIT_UNAVAILABLE"}` 이다 — 코드가 상한을 지어내지 않는다.
- 옛 `/messages` 는 스트림 원장을 쓰지 않아 그 경로로 보낸 턴은 답장 상한에 더해지지 않는다(막기만 한다).

## Store In-app Purchase

앱(iOS·안드로이드)은 같은 크레딧을 스토어 소모성 상품으로 판다(ADR-0031).

- `app_config.iap.products` 가 패키지 id → 스토어 상품 ID 를 정한다. `GET /api/v1/credits/packages` 는
  앱 요청(`X-Client-Platform: ios|android`)에 `store_product_id` 를 더한다(매핑 없으면 null). 웹 응답은 그대로다.
  앱에 보이는 상품은 **판매 중(가격 > 0)이고 매핑이 있는 것**이다.
- `payment.iap_enabled` 가 false 면 지급 라우트가 503 `IAP_DISABLED` 다. 환불 회수는 계속 받는다.
- 지급은 웹 결제와 같다 — 유상·무상 lot 을 나누고 유상에 `credit.paid_expire_months` 만료를 박으며
  결제 내역에 `expires_at` 이 나온다. 매핑에 있으면 판매 꺼진 패키지라도 이미 결제된 거래는 지급한다.
- 같은 스토어 거래는 한 번만 지급한다(`already_granted`). 다른 회원이 같은 거래를 보내면 409
  `PURCHASE_ALREADY_USED` 다.
- 스토어 환불(애플 `REFUND`·`REVOKE`, 구글 voided)은 `payment_cancel` 로 회수한다. 이미 쓴 몫은 회수되지 않는다.
- 결제 전 본인인증(`PAYMENT_ADULT_REQUIRED`)은 적용하지 않는다.
- 패키지 201~204(550·1200·2500·6500 크레딧)는 migration 118 이 가격 0 으로 넣었다. 가격을 적으면 열린다.

## Credit Expiry Lifecycle

적립 때 유료와 무료는 별도 lot으로 만든다. `bonus_expire_days=0`과 `paid_expire_months=0`은
만료 없음이다.

결제로 산 유료 크레딧은 결제 시점부터 `credit.paid_expire_months`(처음 값 12)개월 뒤에
소멸한다. KG이니시스 포인트 충전 입점조건이 "결제 시점부터 1년 이내 사용, 미사용분 소멸"을
요구하고 충전 화면이 그렇게 고지한다. 기간은 달력으로 센다 — 일수로 세면 윤일을 건너는 해에
하루 먼저 끝난다. 만료일은 적립하는 순간 lot에 기록하므로 설정을 바꿔도 이미 산 크레딧의
기한은 달라지지 않는다. migration 103 이전에 팔린 유료 lot은 `expires_at`이 비어 있고
소멸하지 않는다 — 고지하지 않은 유효기간을 사후에 적용하지 않는다.

소비 전 만료 lot을 0으로 만들고 `만료` history/movement를 남긴다. 유료와 무료를 가리지
않는다. 소비 순서는 유효한 무료 만료일 오름차순, 만료 없는 무료, 유료 만료일 오름차순,
만료 없는 유료다.

콘텐츠 구매 환불은 원래 소비 movement를 따라 같은 lot으로 되돌린다. 이미 만료된 lot의
몫은 유료든 무료든 복원하지 않고, 아직 유효한 몫만 복원한다. 권한은 같은 transaction에서
revoked 처리한다.

`GET /members/me/payments`는 내역마다 `paid_amount`, `free_amount`, `created_at`과 그
내역으로 들어온 크레딧의 `expires_at`을 낸다. 유료와 무료의 기한이 다르면 유료 것을 낸다.

## Content Delivery

캐릭터가 `ADULT`이면 Content Access Domain의 연령 자격을 먼저 만족해야 한다. 연령 자격은
구매 권한을 대신하지 않고 구매 권한도 연령 자격을 우회하지 않는다.

무료 쇼츠는 기존처럼 URL을 응답한다. paid 쇼츠는 활성 entitlement가 있을 때만 원본과
재생 variants를 응답한다. 썸네일과 상품 메타데이터는 잠긴 상태에서도 노출할 수 있다.
primary 상품이 빠진 paid 쇼츠는 fail-closed로 URL을 숨긴다.

`character_clip.access_tier`와 레거시 `character_action.access_tier`가 `paid`이면 특별행동
entitlement가 없을 때 URL을 숨긴다. 목록은 `locked`, `lock_reason`, `owned`, `credit_price`,
`asset_ref`를 제공한다. 자동 재생용 `/call-clips`에서는 유료·성인 특별행동을 아예 제외한다.
특별행동에는 기간제·환불 상태가 아직 없으며 구매는 영구 권한이다.
