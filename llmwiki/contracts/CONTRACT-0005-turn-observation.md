---
schema_version: "llmwiki-1.0"
id: "CONTRACT-0005"
type: "contract"
title: "Turn Observation Pass-through Contract"
description: "Optional on-device camera observation (contract v1) on user turns: api-svc validation rules, chat-svc wire shape, and the never-persist invariant"
status: "draft"
owners:
  - "TBD"
tags:
  - "chat"
  - "contract"
  - "observation"
applies_to:
  - "app/api/schemas/chat_stream.py"
  - "app/api/schemas/conversation.py"
  - "app/api/schemas/dev_chat.py"
  - "app/services/chat_stream/observation.py"
  - "app/services/chat_stream/observation_contract.json"
  - "app/services/chat_stream/upstream.py"
  - "app/services/character/chat_svc.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-10-09-turn-observation.md"
  - kind: "test"
    path: "tests/test_turn_observation.py"
  - kind: "test"
    path: "tests/test_conversation_stream_api.py"
related_docs:
  - "CONTRACT-0001-conversation-send-message.md"
verification: "corroborated"
created_at: "2026-10-09"
updated_at: "2026-10-09"
---
# Turn Observation Pass-through Contract

## Boundary

iOS 가 사용자의 발화가 끝난 순간 카메라·소리에서 본 사실을 다음 턴 요청에 `observation` 으로 싣는다.
api-svc 는 **검증만** 하고 chat-svc 로 넘긴다. 해석과 문구는 chat-svc 몫이다. 정본 계약은
ondevice-observation-handoff `docs/ondevice-observation/observation-contract-v1.json` 이고, api-svc 는
검증에 필요한 부분만 `app/services/chat_stream/observation_contract.json` 에 옮겨 두었다.

받는 곳:

| 엔드포인트 | 필드 | chat-svc 로 |
|---|---|---|
| `POST /api/v1/conversations/{ref}/messages:stream` | `observation` | `POST /v1/runs/{run}/messages:stream` body 의 `observation` |
| `POST /api/v1/conversations/{ref}/messages` (옛 경로) | `observation` | `POST /v1/runs/{run}/messages` body 의 `observation` |
| `POST /api/v1/dev/chat/runs/{run}/messages:stream` (개발용) | `observation` | 위 스트림과 같다 |

opening 요청(`OpeningStreamRequest`)은 바꾸지 않았다 — `extra="forbid"` 라 `observation` 을 실으면 422 다.

## Wire

```json
{
  "userMessage": "응 그래",
  "clientMessageId": "c-1",
  "targetAttempt": 1,
  "observation": {
    "v": 1,
    "camera": "on",
    "items": [
      {"key": "face.mouth_open", "for_s": 2.4, "ago_s": 0.0, "count_5m": 2},
      {"key": "hand.open_palm", "for_s": 1.1, "ago_s": 0.0, "side": "right", "where": "on_mouth"}
    ]
  }
}
```

- 관찰 객체 안은 계약 그대로 snake_case 다. 바깥 키만 기존처럼 camelCase 다.
- 넘길 관찰이 없으면 `observation` 키 자체를 싣지 않는다. 관찰 없는 턴의 와이어는 이 변경 전과 같다.
- 최상위의 모르는 필드는 넘기지 않는다. 항목은 받은 그대로 넘긴다(값을 고치지 않는다).

## Validation

- 관찰 때문에 턴이 422 가 되는 일은 없다. 틀린 관찰은 버리고 대화는 그대로 간다.
- 직렬화한 원본(UTF-8, 공백 없는 JSON)이 2048 바이트를 넘으면 전체를 버린다.
- 객체가 아님, `v` 가 정수 1 이 아님, `camera` 가 `on`·`off`·`denied` 밖, `items` 가 배열이 아님, 항목이 12개를 넘음 → 전체를 버린다.
- `camera` 가 `off`·`denied` 이거나 남은 항목이 없으면 관찰이 없는 턴과 같다.
- 항목 단위로 버리는 경우: 모르는 키, 모르는 필드, `ago_s` 없음 또는 0–20 밖, `for_s` 가 0–600 밖이거나 사건(event) 키에 붙음, `side`(`left`·`right`)·`where`(11종)가 `hand.*` 밖에 붙거나 값이 틀림, `count_5m` 이 2–20 정수가 아니거나 셀 수 없는 키에 붙음, `gap_s` 가 5–3600 정수가 아니거나 `presence.returned` 밖에 붙음, `weak`·`repeat` 가 bool 아님. bool 은 숫자로 받지 않는다.
- 범위를 넘은 값을 잘라 맞추지 않는다. 잘라 쓰면 기기가 보내지 않은 사실을 만드는 셈이다.
- `status.multiple_people` 이 있으면 그 항목 하나만 남긴다. `presence.absent` 가 있으면 `face.`·`eyes.`·`brows.`·`head.`·`hand.`·`hands.`·`body.`·`position.` 항목을 지운다. 기기가 지키기로 한 규칙이지만 서버에서도 한 번 더 건다.

## Never Persist

- 관찰은 `chat_stream_turn`(`user_message`·`user_message_fingerprint`), `chatting_history`, 원장 어디에도 들어가지 않는다.
- 같은 `client_message_id` 의 재시도가 다른 관찰을 실어도 같은 턴이다. fingerprint 는 메시지만으로 정한다 — 관찰이 들어가면 재시도가 409 로 읽힌다.
- 로그에는 버린 이유 코드(`chat_stream.observation_dropped reason=...`)와 개수(`chat_stream.observation_items_dropped dropped=N kept=M`)만 남는다. 키·값은 남기지 않는다.

## Change Guidelines

- 계약에 키·enum 값이 더해지는 것은 v1 안의 추가다. 배포 순서는 chat-svc 문구 → api-svc 허용 목록 → iOS 다. api-svc 는 모르는 키를 버리므로 옛 서버도 안전하다.
- 허용 목록을 갱신할 때는 `observation_contract.json` 과 `tests/test_turn_observation.py` 의 정본 키 목록을 같이 바꾼다. 시험은 handoff 폴더를 읽지 않는다.
- 키 이름·필드 의미·단위가 바뀌면 v2 다. 그때는 `v` 검사부터 바꾼다.
- chat-svc `SendMessageBody` 는 모르는 필드를 무시하므로, chat-svc 가 렌더링을 배포하기 전에 api-svc 가 먼저 넘겨도 턴이 깨지지 않는다.

## Related Tests

- `tests/test_turn_observation.py` — 옮긴 계약과 정본 키 목록 비교, 검사 규칙, 스키마가 422 를 내지 않음, 두 와이어에 관찰이 있을 때만 실림.
- `tests/test_conversation_stream_api.py::test_stream_forwards_observation_without_touching_turn_ledger` — 스트림 라우트가 관찰을 넘기고 원장의 user_message·fingerprint 는 그대로이며, 다른 관찰을 실은 재시도가 같은 턴으로 읽힘.
