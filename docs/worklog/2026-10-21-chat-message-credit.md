# 2026-10-21 채팅방 메시지 크레딧 (api-svc)

## 무엇을 바꿨나

여자친구 채팅방(통화 밖 글 채팅)의 사용자 메시지 한 개에 `price.chat_message_cost`(migration 148, 10)를 받는다 — `b732fe6` (브랜치 `feat/chat-message-credit`).
스테이지 재도전 과금은 확인만 했다(고칠 것 없음, 회귀 테스트 추가).

## 왜

대표 지시. 통화 안의 턴은 분 과금(147)이 받으므로 "걸려 있는 통화가 없는 메시지" 만 받는다. 서버에는 글 채팅의
단계 게이트가 없어서(ADR-0020) 단계로 거르지 않는다 — 거르면 API 직접 호출이 공짜다.

- `messages:stream`: 턴을 원장에 넣는 트랜잭션에서 받는다(키 `chat-message:{turn_id}`). 모자라면 402, 턴 없음.
- 생성 전에 턴을 지우는 실패(`_delete_unbound_turn`)는 같은 트랜잭션에서 돌려준다 — 앱은 메시지마다 새
  `client_message_id` 를 만들어서, 돌려주지 않으면 다시 보낼 때 또 낸다.
- 옛 `POST /messages`: 위임 전에 받고(키 `chat-message:req:{request_id}`) 위임이 실패하면 돌려준다.

## 지금 진행 중인 것

- 클라이언트: Android 채팅방 402 처리·가격 안내는 frontend `feat/chat-message-credit` PR. 웹 채팅방은 읽기 전용
  (서버 403 `TEXT_CHAT_DISABLED`)이라 바뀐 것이 없다. iOS 채팅방은 손대지 않았다(사용자 지시) — 402 면 "오류" 알림에
  `INSUFFICIENT_CREDIT` 가 그대로 보이고 보낸 말풍선이 남는다.
- migration 148 은 어느 DB 에도 적용하지 않았다. 배포하지 않았다. 147 이 먼저 올라가야 한다.

## 다음 세션이 알아야 할 것

- 끄기: `UPDATE app_config SET value='0' WHERE key='price.chat_message_cost';` (트랜잭션에서 바로 읽는다).
- 되돌리기: `alembic downgrade 147_call_credit_billing` 은 행 하나만 지운다.
- 생성이 시작된 뒤의 실패(chat-svc 생성 실패, upstream 연결 실패)는 돌려주지 않는다. 같은 턴 재시도는 무료.
- 스위트 시드(`tests/app_settings_seed.py`)는 0 이다. 과금 테스트는 `tests/routes/test_chat_message_credit.py`.
- 149 를 만들면 `down_revision = "148_chat_message_credit"`, `tests/migrations/test_clean_rollout_chain.py` head 단언도 고친다.
