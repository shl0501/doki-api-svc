# 2026-10-09 턴 카메라 관찰 전달 (api-svc)

## 무엇을 바꿨나

`d407086` — 스트림·옛 `/messages`·dev 스트림 요청에 선택 필드 `observation`(관찰 계약 v1)을 받아 검사하고, 통과한 것만 chat-svc body 의 `observation` 으로 넘긴다. 브랜치 `feat/turn-observation`, push 하지 않았다.

## 왜

iOS → api-svc → chat-svc 로 이어지는 관찰 계약에서 api-svc 는 검증만 맡는다. 틀린 관찰 때문에 턴이 막히면 안 되고(422 없음), 얼굴·손 사실이라 원장·이력·로그에 남기면 안 된다. 같은 client_message_id 재시도가 다른 관찰을 실을 수 있어 fingerprint 는 메시지만으로 정한다.

## 지금 진행 중인 것

- chat-svc 렌더링(관찰 블록)과 iOS 송신은 이 커밋 밖이다. chat-svc `SendMessageBody` 는 모르는 필드를 무시하므로 api-svc 가 먼저 나가도 안전하다.

## 다음 세션이 알아야 할 것

- 허용 어휘는 `app/services/chat_stream/observation_contract.json`. 정본(ondevice-observation-handoff `observation-contract-v1.json`)에 키가 더해지면 이 파일과 `tests/test_turn_observation.py` 의 `CANONICAL_KEYS` 를 같이 갱신한다. 배포 순서는 chat-svc → api-svc → iOS.
- `presence.absent` 규칙은 계약대로 eyes·brows 도 지운다.
- 되돌리기: 이 커밋을 revert 하면 된다. 스키마·마이그레이션 변경은 없다.
