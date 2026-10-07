# 2026-10-07 웹 기능별 무료 규칙과 하루 상한

## 무엇을 바꿨나
- api-svc 5a00188 (`feat/web-free-unlocks`, `feat/paypal-direct` 위): 웹(`X-Client-Platform: web`)만 기능별 무료.
  사진·private 아닌 특별행동은 0 크레딧(행은 남김), 숏츠·"너에게만"·private 특별행동은 유료.
  웹 통화 밖 글 채팅 403, 하루 상한 셋(사진 30·특별행동 30·통화 답장 100). 마이그레이션 124_web_free_limits

## 왜
- 웹은 해외 무료 스위치(`pricing.overseas_free`)를 타지 않는다. 그 스위치는 앱 전용으로 남는다
- 무료라도 행을 남겨야 하루 상한을 셀 수 있고, 한 번 연 것이 다음 접속에도 열려 있다
- 특별행동 소장 행은 `credit_history_id` NOT NULL·`credit_price > 0` 이라 124 가 NULL·`>= 0` 으로 풀었다.
  0 원 `credit_history` 를 지어 넣으면 결제 내역에 "0 크레딧" 줄이 하루 수십 개 쌓여서 버렸다
- 사진 해금(`member_photo_unlock`)은 원래 nullable 이라 스키마를 건드리지 않았다

## 지금 진행 중인 것
- 웹 프론트가 아직 이 계약을 모른다: 무료 항목을 `expected_credit_price: 0` 으로 보내야 하고(옛 가격이면 409 PRICE_CHANGED
  `credit_price: 0`), 429 `DAILY_FREE_UNLOCK_LIMIT_REACHED`(kind photo|special_clip)·`DAILY_REPLY_LIMIT_REACHED`,
  403 `TEXT_CHAT_DISABLED`, 503 `DAILY_LIMIT_UNAVAILABLE` 을 처리해야 한다
- 푸시·PR 은 하지 않았다

## 다음 세션이 알아야 할 것
- 배포 순서: 124 마이그레이션이 먼저(상한 행이 없으면 웹 무료 해금·통화가 503)
- 124 downgrade 는 무료 소장 행(`credit_history_id IS NULL`)을 지운다
- 옛 `POST /conversations/{ref}/messages` 는 `chat_stream_turn` 을 쓰지 않아 그 경로 턴은 답장 상한에 더해지지 않는다(막기만 함)
- 상한 값 바꾸기: `UPDATE app_config SET value = '50' WHERE key = 'web.daily_call_replies';` (캐시 30초)
