---
schema_version: "llmwiki-1.0"
id: "CONTRACT-0001"
type: "contract"
title: "Conversation Send Message API Contract"
description: "POST /api/v1/conversations/{character_ref}/messages request/response contract consumed by Android (and iOS later)"
status: "draft"
owners:
  - "johnhuh619"
tags:
  - "contract"
  - "chat"
  - "api"
applies_to:
  - "app/api/routes/conversations.py"
  - "app/api/schemas/conversation.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-07-15-chat-v1-handle-contract-gap.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-10-call-speaker-toggle-and-voice-replay.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-29-local-generation-removal.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-09-turn-observation.md"
  - kind: "test"
    path: "tests/routes/test_conversations_send.py"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-21-chat-message-credit.md"
related_docs:
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
  - "../decisions/ADR-0008-character-chat-port.md"
  - "../decisions/ADR-0009-reply-bubble-segmentation.md"
  - "CONTRACT-0003-conversation-turn-voice-replay.md"
  - "CONTRACT-0005-turn-observation.md"
verification: "corroborated"
created_at: "2026-07-15"
updated_at: "2026-10-21"
review_after: "2027-01-15"
---
# Contract

## Boundary

`POST /api/v1/conversations/{character_ref}/messages` — 서버(backend2)와 모바일 클라이언트
(frontend-android 현재, iOS 예정) 사이의 채팅 턴 API. 클라이언트 중립 계약이며 특정
클라이언트의 모델 형태에 맞추지 않는다.

## Stable Behavior

- `character_ref`: 전부 숫자면 character id, 아니면 `character.handle`로 해석. 미해석 시 404.
- Request: `{"message": "<text>", "tts_client_id": null, "stage": 1}` —
  `message` 가 빈 문자열/공백만이면 422. 나머지 둘은 선택이며 아래 두 줄이 의미다.
- `tts_client_id`: 앱이 스트리밍 게이트웨이에 연 음성 채널 id. **있으면 서버가 mp3 를 만들지
  않는다**(4초 넘게 걸리는데 그 경우 앱이 쓰지 않는다). capability 라서 로그에 남기지 않는다.
  없으면 서버는 항상 mp3 를 합성한다 — 클라이언트 스피커가 꺼져 있어도 마찬가지다. 스피커는
  클라이언트 음소거 전용이라 요청에 실리지 않는다.
- `stage`(기본 `ClipStage.DEFAULT`): 받기만 하고 쓰지 않는다. 서버가 재생 계획을 세우던 때의
  입력이다. 허용값 밖이면 지금도 422다.
- `observation`(선택): 카메라 관찰(관찰 계약 v1). 검사를 통과한 것만 chat-svc `/messages` 에
  `observation` 으로 넘긴다. 틀려도 422 는 없고 관찰만 버린다. 저장하지 않는다. 규칙은
  [CONTRACT-0005](CONTRACT-0005-turn-observation.md).
- Response `201 Created`:

```json
{
  "replies": [{"message_id": 41, "reply": "..."}],
  "room_id": 1,
  "model": "chat-svc",
  "audio_media_key": "",
  "video_media_key": "",
  "audio_url": "https://.../reply.mp3",
  "playback": null,
  "photo": {
    "message_id": 43,
    "photo_id": 2,
    "url": "https://.../original.png",
    "title": "샤워하고 나옴",
    "locked": false,
    "unlock_cost": null
  }
}
```

- 대사는 chat-svc가 만든다. 이 서비스는 턴을 위임하고, 돌려받은 세그먼트를 저장해 응답한다.
- `replies`는 생성 순서를 보존한 문단 세그먼트 배열이며 최소 1개 원소를 가진다. 나누는 일은
  chat-svc가 하고 이 서비스는 다시 나누지 않는다.
- `message_id`는 각 세그먼트의 `chatting_history.id` — 이력 GET과 같은 식별자 공간.
- `audio_media_key`/`video_media_key`는 예약 필드 — v1은 항상 빈 문자열, 클라이언트는 빈 값이면
  미디어 재생을 스킵한다.
- `audio_url`은 응답을 읽는 mp3다. `tts_client_id`가 있거나 TTS 미설정·실패면 `null`이고
  클라이언트는 무음으로 재생한다. 재생 길이는 싣지 않는다 — 클라이언트가 로드하며 얻은 값으로
  발화 영상의 왕복 구간을 맞춘다(글자 수 추정보다 정확하다).
  이 폴백 경로의 턴은 스트림 턴 id가 없으므로 [CONTRACT-0003](CONTRACT-0003-conversation-turn-voice-replay.md)
  의 다시 듣기를 쓸 수 없고, `audio_url`이 있을 때만 클라이언트가 그 주소로 다시 튼다.

- 문서 이력: 2026-09-10 이전의 이 문서는 요청 예시에서 `tts_client_id`·`stage`를, 응답 예시에서
  `audio_url`을 빠뜨리고 있었다. 세 필드 모두 코드에는 그전부터 있었으므로
  (`app/api/schemas/conversation.py`) 코드 기준으로 채웠다.
  필드 추가가 아니라 누락 보정이며 와이어 동작을 바꾸지 않는다.
- `playback`은 항상 `null`이다. 서버는 재생 계획을 세우지 않는다. 입이 움직이는 세그먼트로
  바뀐 뒤로 말한 뒤의 몸짓만 앱이 `POST /characters/{id}/followup-clip`으로 따로 청한다.
  필드는 계약에 있는 자리라 남아 있다.
- idle 클립 목록은 `GET /characters/{id}/call-clips`의 `idle`(무드별 dict)로 받는다.
- `photo`는 이번 턴에 캐릭터가 보낸 사진이고, 없으면 `null`이다. 사진을 보낼지는 서버가
  정한다 — 쿨다운(운영 설정 `photo.cooldown_turns`, ADR-0026)과 후보 소진 여부를 통과해야 한다.
  **상황 태그로는 막지 않는다.** 유저가 사진을 직접 요구한 턴(`사진 보내봐` 등)은
  쿨다운도 건너뛴다.
- 한 방에서 나갈 수 있는 사진은 그 캐릭터의 `live` 자산 수가 상한이다(`chatting_media`
  기록으로 중복 제외). 쿨다운은 총량이 아니라 소진 속도를 정한다.
- `locked=true`인 사진은 `photo.url`이 `null`이다. 원본 주소는 어느 클라이언트에도 싣지 않는다
  ([ADR-0032](../decisions/ADR-0032-signed-media-urls-and-access-class-keys.md)). 대신 흐린 사본이
  `photo.preview_url`로 간다(사본이 없으면 `null`). 클라이언트는 그 위에 해금 버튼을 띄운다. 해금은
  `POST /characters/{id}/photos/{photo_id}/unlock`이고, 해금 뒤에는 `locked`가 `false`로 바뀌고 `url`이 채워진다.
  해금은 크레딧을 뺀다. 요청 모양과 오류는 [Credit Commerce Domain](../domains/credit-commerce.md)에 있다.
  2026-10-08 이전에는 웹에 잠긴 사진의 원본 주소를 내려주고 화면에서 흐렸다 — 그 어긋남은 이 변경으로 없어졌다.
- `photo.message_id`는 사진 행(`chatting_history.message_type='photo'`)의 id다. 이력 GET의
  `messages[].photo`와 같은 식별자 공간이라, 채팅방 재진입 시 같은 사진이 같은 자리에 복원된다.
- 같은 사진은 한 방에 두 번 나가지 않는다(`chatting_media` 기록으로 후보에서 제외).
- 인증: `Authorization: Bearer` 있으면 해당 member. 없으면 `DEBUG=true`에서만 dev 멤버 폴백,
  `DEBUG=false`면 401 + `WWW-Authenticate: Bearer`.
- 에러: 404(캐릭터), 422(검증), 409 `CHAT_STREAM_NOT_AVAILABLE`(채팅을 열지 않은 캐릭터),
  502 `CHAT_DELEGATION_UNAVAILABLE`(chat-svc에 턴을 맡기지 못함 — 이때 이력 0행 보장, 재시도 안전).
- 크레딧(2026-10-21, migration 148): 걸려 있는 통화가 없으면(채팅방) 위임 전에 메시지 값
  `price.chat_message_cost` 를 받는다(키 `chat-message:req:{request_id}`). 모자라면
  `402 {"code": "INSUFFICIENT_CREDIT", "message", "required", "available"}` 이고 이력 0행이다.
  위임이 실패하면(502 등) 받은 값을 돌려준다. 통화 안의 턴·게스트·해외 무료·가격 0 은 받지 않는다.
  규칙은 [Credit Commerce Domain](../domains/credit-commerce.md)의 Chat Message Credit 이다.

## Unstable Or Internal Details

- `model` 문자열 값 — 지금은 늘 `"chat-svc"`다. 표시는 가능하나 분기 금지.
- 세그먼트 분절 기준 — chat-svc의 내부 구현이다. 클라이언트는 배열만 소비한다.
- 응답 지연(chat-svc 생성 시간에 달렸다) — 클라이언트 read timeout은 60s 이상 권장.

## Consumers

- frontend-android `core/network/ChatApi.kt` (`ChatSendResponseDto` — snake_case `@SerialName`).
- iOS(frontend2) — 연동 시 이 문서를 계약 기준으로 사용.

## Producers

- `app/api/routes/conversations.py::send_conversation_message` →
  `app/services/character_chat/service.py::send_message`.
- 대사: chat-svc(`app/services/character/chat_svc.py::send_turn`).
- 사진 선택: `app/services/character/photo_plan.py::plan_photo`.
  이력 복원: `app/services/conversation/service.py::photos_for_messages`.

## Change Guidelines

- 필드 제거·의미 변경은 양 클라이언트 배포와 동기화해야 한다 — 서버만 먼저 배포하면 구 계약을
  기대하는 클라이언트가 파싱 실패한다(v1.1 전환에서 실측: 구 서버 프로세스 + 신 클라이언트 조합이
  같은 방식으로 깨짐. 계약 변경 배포는 서버 재기동 확인 포함).
- 필드 추가는 안전(클라이언트가 unknown key 무시 설정).
- 스트리밍 전환 시에도 세그먼트 단위 식별(`message_id`)과 배열 의미는 유지한다(ADR-0009 §5).

## Related Tests

- `tests/routes/test_conversations_send.py` — 201 형태, 404, 422, 401 게이트, dev 폴백.
- `tests/services/character_chat/test_send_message.py` — 무저장 invariant, 세그먼트 순서.
- `tests/routes/test_conversations_photo.py` — `photo` 필드 형태, 잠금 시 `url` 미노출, 이력 복원.
- `tests/services/test_photo_plan.py` — 태그 게이트·쿨다운·후보 소진·무드 우선순위.
- `tests/services/character_chat/test_send_message_photo.py` — 사진 행 기록, 대화 글과의 구분.

## Related Documents

- [ADR-0020](../decisions/ADR-0020-conversation-progression-ownership.md) — 대사 생성과 진행 판정의 소유.
- [ADR-0008](../decisions/ADR-0008-character-chat-port.md), [ADR-0009](../decisions/ADR-0009-reply-bubble-segmentation.md) — 대체된 옛 결정.
- [CONTRACT-0003](CONTRACT-0003-conversation-turn-voice-replay.md) — 같은 통화 턴의 음성 다시 듣기.

## Open Questions

- **캐릭터 핸들 운반 갭**: 안드로이드가 표시명 lowercase("Vivian"→"vivian")로 `character_ref`를
  유도한다. 표시명과 handle이 다른 캐릭터(비ASCII·복수 단어)가 추가되면 404로 깨진다.
  두 번째 캐릭터 또는 캐릭터 목록 API 연동 전에, 클라이언트 내비게이션에 명시적 handle 필드를
  운반하도록 교체해야 한다 (근거: `llmwiki/raw/2026-07-15-chat-v1-handle-contract-gap.md`).
