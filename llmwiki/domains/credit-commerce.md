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
  - "app/services/credit/call_billing.py"
  - "app/services/credit/signup_bonus.py"
  - "app/services/credit/attendance.py"
  - "app/services/credit/chat_billing.py"
  - "app/services/credit/offerwall.py"
  - "app/api/routes/offerwall.py"
  - "app/api/routes/conversations.py"
  - "app/api/routes/conversation_stream.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-11-06-offerwall-postback.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-11-04-monthly-subscriptions.md"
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
  - kind: "raw"
    path: "llmwiki/raw/2026-10-21-call-credit-billing.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-21-chat-message-credit.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-29-stage-challenge-no-refund.md"
related_docs:
  - "../decisions/ADR-0022-credit-commerce.md"
  - "../decisions/ADR-0031-store-in-app-purchase.md"
verification: "corroborated"
created_at: "2026-09-18"
updated_at: "2026-11-06"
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
본문의 `expected_credit_price`는 stale UI 탐지값이다. 한 transaction에서 lot 소비, history,
구매 snapshot 성격의 entitlement를 함께 만든다. 같은 회원·같은 영상은 영구 해금되며 재시도나
재구매로 다시 차감하지 않는다.

특별행동의 잠금과 가격은 관계 단계로 가른다(2026-10-21, 웹·앱 같게). 판정은 서버 관계 단계
(`relationship.get_stage >= GIRLFRIEND_STAGE`)다.

- 여자친구 전: `GET .../special-clips` 의 모든 항목이 `locked=true`, `lock_reason="girlfriend_required"`,
  `url=null`, `credit_price=null` 이고 최상위에 `girlfriend=false`, `locked_reason="girlfriend_required"` 가
  실린다. 구매는 `403 {"code": "GIRLFRIEND_REQUIRED"}`.
- 여자친구: private 가 아닌 탭은 `access_tier` 와 무관하게 `owned=true`·열림이다. 성인·본인인증·지역
  잠금은 그대로 먼저다. 구매를 불러도 차감·기록 없이 성공(`entitlement_id=0`)이다.
- private 는 여자친구여도 한 편씩 산다. 가격은 `app_config.price.private_action_cost`(migration 147, 10)이고
  옛 행동에 운영 API 로 정한 `character_action.credit_price` 가 있으면 그 값이다. 행이 없거나 1 미만이면
  `409 SPECIAL_CLIP_PRICE_UNAVAILABLE`. `price.call_action_cost` 는 더 이상 특별행동 시트의 가격이 아니다
  (옛 `GET .../actions` 목록만 아직 읽는다).
- iOS 는 App Store 1.1.4 때문에 private 를 목록에서 뺀다. `app_config.ios.private_actions_enabled`(공개,
  migration 147 이 false 로 넣는다)를 true 로 두면 iOS 도 private 를 잠금·가격과 함께 받는다. 성인 등급
  숨김과 iOS 숨김 파일(`app_hidden_media_ids`)은 이 스위치와 무관하다.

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

이미 푼 사진은 어떤 키로 다시 요청해도 차감 없이 돌려준다(`(party_id, character_photo_id)` 유일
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
  `credit_history` 의 `(party_id, idempotency_key)` 유일 제약이 DB 에서 막는다.
- 보너스를 줄 수 없어도 본인인증은 성공한다. 게스트에게는 주지 않는다.
- 이미 본인인증한 회원이 나중에 신청하면 다시 인증해야 받는다(재인증도 같은 경로를 탄다).
- 원장에는 `transaction_type` `보너스`, `reference_type` `preregistration` 으로 남는다.

새 신청이 저장되면 `PREREGISTER_NOTIFY_WEBHOOK_URL`(Discord 또는 Slack 수신 웹훅)로 운영자에게
알린다. 응답을 보낸 뒤에 보내고 실패해도 신청에는 영향이 없다. 알림에는 연락처를 가려서 싣는다 —
채널은 회사 밖의 서비스이고 거기 남은 글은 지울 수 없다. 같은 연락처의 재신청은 알리지 않는다.

## Call Credit

2026-10-21 부터 서버가 통화에 크레딧을 받는다(migration 147, `app/services/credit/call_billing.py`).
가격은 공개 `app_config` 이고 행이 없거나 값이 틀리면 0(받지 않음)으로 읽는다. 0 이면 그 과금이 꺼진다.
게스트(체험 횟수로 막는다)와 해외 무료(`viewer_pays_nothing()`) 접속자는 내지 않는다. 웹도 낸다.

| key | migration 147 값 | 뜻 |
|---|---|---|
| `price.call_credit_cost` | 30 | 스테이지 도전 한 번 |
| `price.call_retry_cost` | 30 | 앱의 재도전 가격 표시용. 서버는 읽지 않는다 |
| `price.girlfriend_call_per_minute` | 30 | 여자친구 통화 1분 |
| `promo.signup_bonus_credits` | 200 | 가입 보너스(무상) |

- 스테이지 도전: `POST /conversations/{id}/calls` 가 **새 통화 행을 만들 때**, 진행 단계가 여는 챕터에 턴
  예산이 있으면 받는다(키 `call:{call_id}:start`). 통화 행과 한 transaction 이라 모자라면 402 이고 통화가
  남지 않는다. 이어하기·중복 요청은 받지 않는다.
- 여자친구 통화: 관계 단계가 여자친구 이상이고 그 판의 챕터(묶였으면 `video_chatting.character_stage_id`,
  아니면 진행 단계가 여는 챕터)에 턴 예산이 없으면 1분씩 **앞으로** 산다. `video_chatting.billed_until`
  전이면 통과, 지났으면 다음 1분을 사고 `billed_minutes += 1`, `billed_until = now + 60s`(키
  `call:{call_id}:min:{n}`). 사는 자리는 통화 시작·이어하기, `messages:stream`·`opening:stream`·
  `/calls/{id}/reaction` 접수 직전, `POST /calls/{id}/tick` 이다. 떠나 있던 시간은 받지 않는다.
- 통화 행을 `FOR UPDATE` 로 잠그고 판정해 tick 과 턴이 같은 분을 두 번 사지 않는다. 잠금 순서는
  pair → 통화 → 지갑. 원장 `(party_id, idempotency_key)` 유일 제약이 마지막 방어선이다.
- 응답: 통화 시작의 `billing{per_minute, billed_until, billed_minutes}`(여자친구 통화가 아니면 null),
  tick 의 `{billed_until, billed_minutes, per_minute, credit_balance}`. 부족은
  `402 {"code": "INSUFFICIENT_CREDIT", "message", "required", "available"}`.
- 원장에는 `transaction_type` `사용`, `reference_type` `video_chatting`, `reference_id` 통화 id 로 남는다.

- 재도전: 실패(`/end` 판정 실패)·포기(`/abandon`)·run 종료로 닫힌 판 뒤의 `POST .../calls` 는 언제나 새 통화
  행이고 매번 도전 값을 받는다. 통화 행이 `active` 로 되돌아가는 경로는 없다. 무료는 살아 있는 `active` 통화로
  돌아가는 이어하기뿐이다(`tests/routes/test_call_credit.py::test_every_stage_retry_is_charged_again`).
- 도전 값은 돌려주지 않는다(2026-10-29, [raw](../raw/2026-10-29-stage-challenge-no-refund.md)). 통화를 거는 순간 스테이지
  도전이 시작되고, 그 판에서 답을 받았는지(연결)는 도전 값과 별개다
  (`test_stage_challenge_is_not_refunded_when_the_call_got_no_answer`). 2026-10-27~10-29 사이에 나간 환불(키
  `call:{call_id}:start:refund`)은 원장에 그대로 남는다.

## Chat Message Credit

2026-10-21 부터 채팅방(통화 밖 글 채팅) 메시지 한 개에 `price.chat_message_cost`(공개, migration 148 이 10 으로
넣는다)를 받는다(`app/services/credit/chat_billing.py`). 0 이거나 행이 없거나 값이 틀리면 받지 않는다.

- 채팅방인지는 "걸려 있는 `active` 통화가 없는 사용자 메시지" 로 가른다. 통화 밖 글 채팅은 여자친구에게만 열리는
  기능이고(ADR-0015) 클라이언트도 그렇게 막지만, 서버에는 글 채팅의 단계 게이트가 없다(ADR-0020). 과금도 단계를 묻지 않는다 — API 를 직접 부르면 단계와 무관하게
  글 채팅이 되므로 단계로 거르면 그 길이 공짜가 된다.
- 통화 안의 턴은 받지 않는다(분 과금이 받는다). 오프닝(`opening:stream`)도 사용자가 보낸 것이 아니라 받지 않는다.
- 게스트와 해외 무료(`viewer_pays_nothing()`)는 내지 않는다. 웹은 통화 밖 글 채팅이 `403 TEXT_CHAT_DISABLED` 로
  먼저 막혀 이 과금에 닿지 않는다.
- `messages:stream`: 턴을 원장(`chat_stream_turn`)에 새로 넣는 트랜잭션에서 받는다(키 `chat-message:{turn_id}`).
  모자라면 롤백해 턴이 남지 않고 생성도 시작하지 않는다. 같은 `client_message_id` 재시도는 같은 턴이라 다시 받지 않는다.
  생성 전에 턴을 지우는 실패(run 확보 실패, 오래된 미바인딩 턴 회수, 미완료 상한 정리)는 같은 트랜잭션에서 돌려준다(키
  `chat-message:{turn_id}:refund`, 원래 lot 으로, 그 사이 만료된 몫은 되살리지 않는다).
- 채팅 턴의 입구는 `messages:stream` 하나다. 비스트림 `POST /conversations/{ref}/messages` 는 2026-10-29 에 은퇴해 `405` 이고 값을 받지 않는다([CONTRACT-0001](../contracts/CONTRACT-0001-conversation-send-message.md)).
- 생성이 시작된 뒤의 실패(chat-svc 생성 실패, upstream 연결 실패)는 돌려주지 않는다. 같은 턴의 재시도는 다시 받지 않는다.
- 원장에는 `transaction_type` `사용`·`환불`, `reference_type` `chat_message` 로 남는다. 부족은
  `402 {"code": "INSUFFICIENT_CREDIT", "message", "required", "available"}`.

## Signup Bonus

소셜 로그인으로 **새 회원이 만들어질 때**(`get_or_create_social_member` 의 `is_new`)
`promo.signup_bonus_credits` 만큼 무상 크레딧을 준다(`app/services/credit/signup_bonus.py`). 회원 행과 한
커밋이다. 키는 `signup-bonus`, `transaction_type` `보너스`, `reference_type` `signup`, 유효기간은
`credit.bonus_expire_days`. 게스트 세션·기존 회원 재로그인·심사 계정 로그인은 받지 않는다. 설정을 못 읽으면
로그인은 성공하고 보너스만 빠진다.

## Attendance Reward

MY 탭 출석(2026-10-21, migration 147, `app/services/credit/attendance.py`). 하루 경계는 한국 자정이고
`member_attendance` 에 회원·한국 날짜마다 한 줄을 남긴다(`(member_id, attend_date)` 유일).

- 보상표는 `promo.attendance.rewards`(공개, `[10,10,20,20,30,30,50]`), 스위치는 `promo.attendance.enabled`(공개, true).
  행이 없거나 틀리면 꺼짐으로 본다.
- 칸: 어제 줄이 있고 그 칸이 7 미만이면 +1, 아니면 1. 끊기거나 7일차를 받은 다음 날은 1일차다.
- 무상 크레딧으로 주고 **만료가 없다**(`credit.bonus_expire_days` 를 읽지 않고 무기한을 명시). 키
  `attendance:{YYYY-MM-DD}`, 사유 `출석 보상 N일차`, `transaction_type` `보너스`.
- `GET/POST /api/v1/members/me/attendance`. `streak` 는 보상표 칸과 같은 축이다 — 출석했으면 오늘 칸,
  아직이면 오늘로 이어질 직전 칸(끊겼거나 7일차를 마쳤으면 0). 같은 날 두 번째 POST 는 200
  `already=true, granted=0`. 게스트 `403 GUEST_NOT_ALLOWED`, 꺼짐 POST `403 ATTENDANCE_DISABLED`(GET 은
  `enabled=false`).

## Offerwall Reward

오퍼월(무료 충전소, 2026-11-06, migration 183, `app/services/credit/offerwall.py`). 외부 네트워크가 서버 간
포스트백을 보내면 거래 하나에 한 번 무상 크레딧을 준다. 운영 안내는 `docs/offerwall.md`.

- 공급자 설정은 `app_config.offerwall.providers`(비공개 JSON)이고 migration 183 은 `{}`(모두 꺼짐)로 넣는다.
  서명 시크릿은 환경 설정 `OFFERWALL_SECRET_<키 대문자>` 다. 켜졌는데 시크릿이 없으면 503.
- `GET|POST /api/v1/offerwall/{provider}/postback`: 회원 토큰 없음. 의존성 `verified_offerwall_postback` 이
  꺼진·모르는 공급자 404, 허용 IP 밖 403(`allowed_ips` 가 비면 보지 않는다), 서명 틀림 403 을 먼저 거절하고
  행을 남기지 않는다. 서명 공식은 잠정이다 — 네트워크 사양을 받으면 바꾼다.
- 모르는 회원·게스트(`OFFERWALL_USER_UNKNOWN`), 보상 1 미만·`max_reward` 초과(`OFFERWALL_REWARD_OUT_OF_RANGE`)는
  400 이고 「처리 못 한 알림」(`source` `offerwall`) 행이 남는다. 다른 콜백과 달리 2xx 로 받지 않는다 — 오퍼월은
  성공 응답을 지급 완료로 읽는다.
- `offerwall_reward` 의 `(provider, transaction_id)` 유일 제약과 원장 키 `offerwall:{provider}:{txn}` 이 두 번
  지급을 막는다. 같은 거래의 재전송은 지급 없이 `dup_body`(200)다.
- 출석·피드백처럼 **만료가 없는** 무상 크레딧이다. `transaction_type` `보너스`, `reference_type` `offerwall`,
  `reference_id` 는 `offerwall_reward.id`.
- 회원 식별자는 회원 번호다(추측할 수 없는 공개 식별자가 없다). `GET /api/v1/offerwall/providers`(회원 인증)는
  켜졌고 `title`·`launch_url` 이 있는 공급자만 `{provider, title, url}` 로 내며 `launch_url` 의 `{user_key}` 를
  회원 번호로 채운다. 게스트·설정 오류는 빈 목록이다.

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
- 돈을 받지 않는다: 채팅 사진 해금(`access_tier=paid`). `private` 가 아닌 특별행동은 2026-10-21 부터
  웹·앱 모두 여자친구에게 행 없이 열린다(위 특별행동 규칙) — 아래 "무료라도 행을 남긴다"는 사진에만 남는다.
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
- 웹은 통화 밖 글 채팅을 받지 않는다: `messages:stream` 이 진행 중인 통화가 없으면
  `403 {"code": "TEXT_CHAT_DISABLED"}`. 통화 중 입력한 글은 받는다. 오프닝(`opening:stream`)은 막지 않는다.
- 회원별 하루 상한(한국 자정 기준, `app_config` 공개 행, migration 124):

| key | 기본값 | 세는 것 | 넘으면 |
|---|---|---|---|
| `web.daily_free_photo_unlocks` | 30 | 오늘 `spent_credit=0` 사진 해금 행 | `429 {"code": "DAILY_FREE_UNLOCK_LIMIT_REACHED", "kind": "photo", "limit", "used"}` |
| `web.daily_free_special_clips` | 30 | 오늘 `credit_price=0` 특별행동 소장 행(2026-10-21 부터 새로 생기지 않는다) | `429 {"code": "DAILY_FREE_UNLOCK_LIMIT_REACHED", "kind": "special_clip", "limit", "used"}` |
| `web.daily_call_replies` | 100 | 오늘 `chat_stream_turn`(message, 실패 아님, `video_chatting_id` 있음) | `429 {"code": "DAILY_REPLY_LIMIT_REACHED", "limit", "used"}` |

- 상한 행이 없거나 값이 틀리면 `503 {"code": "DAILY_LIMIT_UNAVAILABLE"}` 이다 — 코드가 상한을 지어내지 않는다.
- 답장 상한은 스트림 원장(`chat_stream_turn`)으로 센다. 채팅 턴의 입구가 스트림 하나라 상한을 비껴가는 턴이 없다.

## Store In-app Purchase

앱(iOS·안드로이드)은 같은 크레딧을 스토어 소모성 상품으로 판다(ADR-0031).

- `app_config.iap.products` 가 패키지 id → 스토어 상품 ID 를 정한다. `GET /api/v1/credits/packages` 는
  앱 요청(`X-Client-Platform: ios|android`)에 `store_product_id` 를 더한다(매핑 없으면 null). 웹 응답은 그대로다.
  앱에 보이는 상품은 **판매 중(가격 > 0)이고 매핑이 있는 것**이다.
- `payment.iap_enabled`가 false면 신규 지급이 503 `IAP_DISABLED`다. 이미 지급된 거래의 재확인(애플·구글)과 환불 회수는 계속 받는다.
- 유상·무상 lot을 나눈다. Apple 구매 패키지의 두 lot은 App Review 3.1.1에 따라 만료되지 않는다.
  Android는 기존 크레딧 만료 설정을 따른다. 매핑에 있으면 판매 꺼진 패키지라도 이미 결제된 거래는 지급한다.
- 지급은 정회원만 받는다(게스트 403 `IAP_MEMBER_REQUIRED`). `GET /payments/iap/apple/status`는 활성 회원에게 판매·검증 설정과 `app_account_token`을 반환한다.
- 스토어가 기록한 구매 회원(애플 `appAccountToken`, 구글 `obfuscatedExternalAccountId`)이 요청 회원과 다르면 `PURCHASE_ACCOUNT_MISMATCH`로 거절한다.
  두 스토어의 입구 규칙은 `app/services/payment/iap/purchase.py` 하나에 있다.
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
기한은 달라지지 않는다.

`credit.paid_expire_months`·`credit.bonus_expire_days` 행이 없거나 값이 틀리면 결제로 산
크레딧을 적립할 수 없으므로 그 일만 닫고 오류 로그를 남긴다(`app/services/payment/credit_expiry.py`).
결제창 준비·빌링키 결제는 주문을 만들기 전에 503 `CREDIT_GRANT_UNAVAILABLE` 로 거절한다. 주문을
연 뒤 행이 사라졌으면 확정 때 PG 결제를 보상 취소로 되돌리고 같은 코드로 답한다. 구글 인앱은
지급 행 없이 같은 코드로 답하고 구매를 소비하지 않는다. Apple 인앱은 만료가 없어 이 행을 읽지 않는다. migration 103 이전에 팔린 유료 lot은 `expires_at`이 비어 있고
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
`asset_ref`를 제공한다. 자동 재생용 `/call-clips`에서는 유료·성인 특별행동과 private 탭(`access_tier` 와 무관)을 아예 제외한다.
여자친구 조건은 `/special-clips` 조회·구매에만 걸고 `/call-clips` 자동 묶음에는 걸지 않는다.
특별행동에는 기간제·환불 상태가 아직 없으며 구매는 영구 권한이다.

## Monthly Subscriptions

신규 Google Play 구독은 일일 문자·통화 이용권과 월별 지갑 크레딧을 분리한다. 상세 상품·API·출시 조건은 [Monthly Subscriptions](../../docs/subscriptions.md)에 있다. 운영 적용 전이며 기능 스위치와 상품별 판매 스위치는 기본 비활성이다.

- 신규 판매를 내릴 때는 `subscription_plan.sales_enabled`만 끈다. 이미 결제된 구독의 갱신·검증·환불·이용권 처리는 유지한다.
- 구독은 서버에서 검증하고 성공 주문별 한 번 지급한 뒤 acknowledge한다. 단품 결제의 consume 경로와 혼합하지 않는다.
- 일일 한도는 한국시간 자정 기준이며 이월하지 않는다. 통화 무료분 이후에는 해당 통화의 현재 분당 가격에 별도 동의를 받아야 한다.
- 환불은 해당 주문의 남은 크레딧 lot만 회수하며 다른 결제 잔액을 차감하지 않는다. 지급 전 도착한 환불도 재지급 방지 기록을 남긴다.
- 구매 전 최신 구독 약관 문서와 동의 시각을 별도로 저장한다. 기존 필수 가입 약관 버전을 올리지 않는다.
- 실제 스토어 결제·갱신·환불, 구버전 앱 호환 및 국가별 가격·약관 검증을 완료하기 전 판매를 활성화하지 않는다.
