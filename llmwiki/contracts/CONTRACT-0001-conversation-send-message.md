---
schema_version: "llmwiki-1.0"
id: "CONTRACT-0001"
type: "contract"
title: "Conversation Send Message API Contract"
description: "Retired non-stream chat turn POST /api/v1/conversations/{character_ref}/messages; messages:stream is the only chat turn entry, and photo rows it stored stay readable through the history GET"
status: "deprecated"
owners:
  - "TBD"
tags:
  - "contract"
  - "chat"
  - "api"
  - "retired"
applies_to:
  - "app/api/routes/conversations.py"
  - "app/api/schemas/conversation.py"
  - "app/services/conversation/service.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-07-15-chat-v1-handle-contract-gap.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-10-call-speaker-toggle-and-voice-replay.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-29-local-generation-removal.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-09-turn-observation.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-21-chat-message-credit.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-29-retire-non-stream-chat-send.md"
  - kind: "test"
    path: "tests/routes/test_chat_message_credit.py"
  - kind: "test"
    path: "tests/routes/test_conversations_photo.py"
  - kind: "test"
    path: "tests/test_api_surface_contract.py"
related_docs:
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
  - "../decisions/ADR-0008-character-chat-port.md"
  - "../decisions/ADR-0009-reply-bubble-segmentation.md"
  - "CONTRACT-0003-conversation-turn-voice-replay.md"
  - "CONTRACT-0005-turn-observation.md"
  - "../domains/credit-commerce.md"
verification: "corroborated"
created_at: "2026-07-15"
updated_at: "2026-10-29"
review_after: "2027-01-15"
---
# Contract

## Boundary

`POST /api/v1/conversations/{character_ref}/messages` 는 2026-10-29 에 은퇴했다. 채팅 턴의 입구는
스트림 `POST /api/v1/conversations/{character_ref}/messages:stream`(`app/api/routes/conversation_stream.py`)
하나다. 같은 경로의 `GET /api/v1/conversations/{character_id}/messages`(이력 조회)는 그대로 있다.

## Stable Behavior

- 은퇴한 경로의 POST 는 라우트가 없어 FastAPI 기본 `405 Method Not Allowed`(`Allow: GET`)다. 메시지 값을
  받지 않고, 이력·스트림 턴을 남기지 않고, chat-svc 를 부르지 않는다.
- 은퇴 이유: 이 경로는 확정이 서비스 commit 과 라우트 commit 으로 갈려, chat-svc 위임이 성공한 뒤 라우트
  commit 이 실패하면 메시지 값은 환불되지 않고 이력은 없는데 chat-svc 에는 턴이 남았다(api-svc 구조 점검
  F19 §4 ⑤). 턴 입구를 스트림 하나로 두어 이 종류의 어긋남이 생길 자리를 없앴다.
- 이 경로에만 있던 두 부가 기능도 함께 없어졌다.
  - 채팅방 사진 첨부(`photo`): 새 사진 행은 생기지 않는다. 이미 저장된 사진 행
    (`chatting_history.message_type='photo'` + `chatting_media`)은 이력 GET 의 `messages[].photo` 로
    계속 나간다. 잠금은 조회 시점에 다시 판정하고, 잠긴 사진은 `url` 이 `null` 이며 흐린 사본이
    `preview_url` 로 간다([ADR-0032](../decisions/ADR-0032-signed-media-urls-and-access-class-keys.md)).
    해금은 `POST /characters/{id}/photos/{photo_id}/unlock` 이다.
  - 응답 mp3 합성(`audio_url`, OpenAI TTS): 서버는 채팅 턴의 mp3 를 만들지 않는다. 턴 음성은 스트림의
    음성 회선(`tts_client_id`)과 [CONTRACT-0003](CONTRACT-0003-conversation-turn-voice-replay.md) 다시 듣기가 맡는다.
- 메시지 값(`price.chat_message_cost`)은 스트림 턴을 원장에 넣는 트랜잭션에서만 받는다. 규칙은
  [Credit Commerce Domain](../domains/credit-commerce.md)의 Chat Message Credit 이다.
- 카메라 관찰(`observation`)은 스트림 요청만 받는다. 규칙은 [CONTRACT-0005](CONTRACT-0005-turn-observation.md).

## Unstable Or Internal Details

- 은퇴 전 계약의 요청·응답 모양(`replies[]`·`audio_url`·`playback`·`photo`)은 Git 이력의 이 문서
  (2026-10-21 판)에 있다. 다시 열지 않는다.

## Consumers

- 없다. frontend(WEB·Android·iOS)는 은퇴 전 별도 PR 에서 이 POST 폴백을 걷었다.

## Producers

- 없다. 지운 것: `app/services/character_chat/service.py`(`send_message`)·
  `app/services/character/photo_plan.py`·`app/services/character/playback.py`·`app/services/tts`·
  `chat_svc.send_turn`·`SendMessageRequest`/`SendMessageResponse`.
- 남은 이력 복원: `app/services/conversation/service.py::photos_for_messages`
  (사진 행 종류 `app/services/character/photo.py::PHOTO_MESSAGE_TYPE`).

## Change Guidelines

- 비스트림 채팅 턴 입구를 다시 만들지 않는다. 같은 일을 하는 입구가 둘이면 확정 경계가 둘이 된다.
- 405 를 410 같은 별도 응답으로 바꾸지 않는다. 라우트 부재가 계약이다.

## Related Tests

- `tests/routes/test_chat_message_credit.py::test_retired_non_stream_post_is_405_and_leaves_nothing` — 405, 이력 0행, 크레딧 변동 0, 스트림 턴 0.
- `tests/test_api_surface_contract.py::test_retired_non_stream_chat_turn_is_not_registered` — 라우트 목록에 POST 가 없고 이력 GET 만 남는다.
- `tests/routes/test_conversations_photo.py` — 저장된 사진 행의 이력 복원, 잠금 시 `url` 미노출, 웹 흐린 사본, 해금 뒤 재판정.

## Related Documents

- [ADR-0020](../decisions/ADR-0020-conversation-progression-ownership.md) — 대사 생성과 진행 판정의 소유, 스트림 턴 확정.
- [ADR-0008](../decisions/ADR-0008-character-chat-port.md), [ADR-0009](../decisions/ADR-0009-reply-bubble-segmentation.md) — 대체된 옛 결정.
- [CONTRACT-0003](CONTRACT-0003-conversation-turn-voice-replay.md) — 스트림 턴의 음성 다시 듣기.

## Open Questions

- 없음. 은퇴 전 Open Question(안드로이드의 캐릭터 핸들 운반 갭)은 이 경로와 함께 대상이 없어졌다.
  스트림도 `character_ref` 를 받으므로 같은 갭이 남아 있는지는 스트림 쪽 클라이언트 계약에서 본다.
