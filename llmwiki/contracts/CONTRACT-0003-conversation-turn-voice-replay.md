---
schema_version: "llmwiki-1.0"
id: "CONTRACT-0003"
type: "contract"
title: "Conversation Turn Voice Replay API Contract"
description: "GET /api/v1/conversations/{character_ref}/turns/{turn_id}/voice manifest and part endpoints that relay voice-svc stored WAV bytes for a committed stream turn"
status: "draft"
owners:
  - "johnhuh619"
tags:
  - "contract"
  - "chat-stream"
  - "voice-svc"
  - "call"
applies_to:
  - "app/api/routes/conversation_voice.py"
  - "app/services/conversation_voice/voice_assets.py"
  - "app/services/chat_stream/context.py"
  - "tests/routes/test_conversation_voice.py"
  - "tests/services/test_voice_assets.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-09-10-call-speaker-toggle-and-voice-replay.md"
  - kind: "test"
    path: "tests/routes/test_conversation_voice.py"
related_docs:
  - "../decisions/ADR-0007-s3-media-key-structure.md"
  - "../decisions/ADR-0018-character-voice-id-uuid.md"
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
  - "CONTRACT-0001-conversation-send-message.md"
verification: "corroborated"
created_at: "2026-09-10"
updated_at: "2026-09-11"
review_after: "2027-03-10"
---
# Contract

## Boundary

`GET /api/v1/conversations/{character_ref}/turns/{turn_id}/voice` 와
`GET /api/v1/conversations/{character_ref}/turns/{turn_id}/voice/parts/{seq}` — 이미 커밋된
스트림 턴의 캐릭터 음성을 **다시 듣기** 위해 api-svc 가 voice-svc 저장 자산의 바이트를 중계하는
경계다. 소비자는 클라이언트(현재 WEB)이고, 원본 소유자는 voice-svc 배달 원장이다.

통화 중 소리는 WebRTC 회선으로 지나가고 남지 않는다. 그러므로 이 경로는 회선의 대체가 아니라
**끝난 턴의 조회**다. 살아 있는 회선(`setMuted`·flush)에는 아무 영향이 없다.

## Stable Behavior

- 인증: `Authorization: Bearer` 필수(`get_stream_member_id` — 다른 스트림 라우트와 같은 검사).
  요청 세션을 잡지 않고 짧은 세션으로 회원 존재를 확인한다.
- `character_ref`: 전부 숫자면 character id, 아니면 `character.handle`(CONTRACT-0001 과 같은 규칙).
- `turn_id`: `chat_stream_turn` 의 턴 id. 소유권은 `resolve_owned_turn` 이 회원·캐릭터·턴을 함께
  확인한다. **없는 턴과 남의 턴은 같은 404 다** — 구분해 주면 턴 id 로 존재 여부를 캐물을 수 있다.
  run 이 아직 붙지 않은 턴도 같은 404 다.
- Manifest `200 OK`:

```json
{
  "turn_no": 3,
  "parts": [
    {"seq": 0, "url": "/api/v1/conversations/vivian/turns/6f1c.../voice/parts/0"}
  ]
}
```

- `parts` 는 `seq` 오름차순이고, 클라이언트는 이 순서대로 이어 재생한다. `url` 은 같은 서버의
  상대 경로이며 **서명되어 있지 않다** — 각 파트 요청도 Bearer 를 실어야 한다.
- Part `200 OK`: 본문은 `audio/wav` 바이트, 헤더는
  `Cache-Control: private, max-age=<voice_replay_cache_seconds>`(기본 3600)와
  `X-Chat-Turn-Id: <turn_id>`. `private` 인 이유는 회원 본인만 볼 수 있는 바이트라 공유 캐시에
  올라가면 안 되기 때문이다.
- 재생 가능 판정은 voice-svc 배달 원장이 한다: `kind == "utterance"` 인 배달 중
  `status == "completed"` 이고 `combined_asset_id` 가 있으며 그 자산이 `stored` 인 것만 파트가
  된다. 같은 `seq` 에 재시도 배달이 여러 개면 목록의 최신본을 쓴다.
- 오류는 모두 `detail` 객체다:

| HTTP | `detail.code` | `retryable` | 언제 |
|---|---|---|---|
| 404 | `VOICE_TURN_NOT_FOUND` | – | 이 턴에 발화 배달이 아예 없다(끼어들기로 취소된 턴 포함). 파트 요청의 `seq` 가 매니페스트에 없을 때도 같다. |
| 409 | `VOICE_TURN_NOT_READY` | – | `committed_turn_no` 가 아직 없다(턴이 커밋되기 전). |
| 409 | `VOICE_TURN_NOT_READY` | `true` | 배달이 진행 중(`accepted`·`rendering`)이거나 자산 본문이 아직 저장 전이다(voice-svc 404·409). |
| 503 | `VOICE_REPLAY_UNAVAILABLE` | – | `VOICE_SERVICE_URL`·`VOICE_SERVICE_TOKEN` 이 설정되지 않아 물어볼 수 없다. |
| 503 | `VOICE_SERVICE_UNAVAILABLE` | `true` | voice-svc 전송 실패·타임아웃·용량 초과·5xx·잘못된 본문. |

- 위 표의 404 와 별개로, 캐릭터를 못 찾거나 소유하지 않은 턴이면 공용 스트림 404 문자열
  (`{"detail": "캐릭터를 찾을 수 없습니다."}` / `{"detail": "턴을 찾을 수 없습니다."}`)이 나간다.
  클라이언트는 코드 없는 404 도 "다시 들을 수 없다"로 같이 처리한다.
- `character.chat_enabled` 가 꺼져 있으면 `409 CHAT_STREAM_NOT_AVAILABLE`(공용 규칙).
- **오프닝은 `turn_no` 0 을 커밋한다.** 준비 여부는 `committed_turn_no is None` 으로만 판정하며
  참·거짓으로 보지 않는다 — 0 은 "아직"이 아니라 첫 마디다.
- 이 두 라우트는 `chat_stream_enabled` 로 게이트하지 않는다. 턴 행 자체가 스트리밍이 돌았을 때만
  생기므로 게이트가 중복이다.

## Unstable Or Internal Details

- voice-svc 쪽 호출 형태(`GET /api/v1/tts/deliveries?run_id&turn_ref[&seq]&limit=100`,
  `GET /api/v1/tts/assets/{id}/content`)와 `limit` 값은 내부 구현이다. 클라이언트는 매니페스트만
  본다.
- 한 턴의 파트 개수. 현재 모든 환경이 chat-svc `RQC_TTS_DISPATCH_MODE=utterance` 로 고정돼 있어
  사실상 1 개지만, `sentence` 모드는 턴당 N 개를 만든다. **계약을 1 개로 못박지 않는 이유가 이것**
  이며, 그래서 매니페스트와 파트를 두 엔드포인트로 나눴다.
- 바이트 상한 `voice_asset_max_bytes`(기본 16 MiB)와 조회 제한 `voice_asset_timeout_seconds`
  (기본 10.0초). 상한을 넘으면 503 `VOICE_SERVICE_UNAVAILABLE` 이다.
- 응답 본문은 stream 이 아니라 **버퍼**로 만든다. 긴 응답이 짧은 lane 의 용량 permit 을 잡고 있지
  않게 하려는 선택이며, 상한이 그 대가다.

## Consumers

- WEB `src/api/callVoiceApi.ts::fetchTurnVoice` → `src/call/useVoiceReplay.ts`. 매니페스트를 받은 뒤
  각 파트를 Bearer 로 받아 Blob → objectURL → 파트마다 `<audio>` 하나를 `ended` 로 잇는다.
  규칙은 `src/domain/callTurnVoice.ts`(`replaySource`·`canReplay`·`replayAnchors`).
- iOS 는 아직 소비자가 아니다(사용자 결정: 웹 선행, iOS 후속).

## Producers

- `app/api/routes/conversation_voice.py::turn_voice_manifest` / `::turn_voice_part`
  (`app/api/router.py` 에서 `conversation_stream.router` 뒤에 등록).
- 소유권: `app/services/chat_stream/context.py::resolve_owned_turn`
  (`conversation_stream._owned_turn` 과 공용).
- 원본 조회: `app/services/conversation_voice/voice_assets.py::VoiceDeliveryClient`.
  lifespan 이 `app.state.voice_delivery_client` 로 배선하며 `rest_client` 풀을 `ChatSvcRest`
  와 공유한다. 배선이 없는 컨텍스트(테스트)는 설정만 보는 일회용 클라이언트로 돈다.

## Change Guidelines

- **signed URL 을 도입하지 않는다.** ADR-0007 이 CloudFront signed URL 을 미뤘고, 바이트를 인증된
  요청이 직접 중계하면 유출될 URL 자체가 생기지 않는다. 서명 방식으로 바꾸려면 ADR-0007 을 먼저
  갱신한다.
- 파트 URL 을 절대 URL 이나 외부 CDN 주소로 바꾸면 Bearer 전달 전제가 깨진다. 클라이언트는
  `<audio src>` 에 그대로 걸 수 없다고 가정하고 만들어져 있다.
- 실패를 조용히 강등하지 않는다. 재생은 소리가 요청의 전부라 503 으로 올려 앱이 다시 시도하게 한다.
- 저작 첫 마디(turn 0)도 이 경로로 재생된다(2026-09-17). chat-svc 가 첫 마디를 다른 턴처럼 voice-svc
  발화 발행으로 보내고, voice-svc 가 발행된 오프닝 자산을 그 배달의 `combined_asset_id` 로 원장에
  남긴다 — turn 0 이 원장에 없으면 그것은 회선 없이 열린 통화다(자막만, 다른 턴과 같다).
- `retryable` 이 붙은 오류를 붙지 않은 것으로 바꾸면 클라이언트가 "아직 준비 중"을 영구 실패로
  표시한다. 오류 코드 추가는 안전하지만 의미 변경은 WEB 배포와 동기화해야 한다.
- 용량: 이 두 라우트의 원격 호출은 `CHAT_REST_SHORT_CONCURRENCY` 예약분과
  `CHAT_REST_HTTP_MAX_CONNECTIONS` 연결 풀을 opening UUID 해석과 공유한다. 제한 시간 10초는
  opening resolver 의 1.5초보다 훨씬 길다 — 상한이나 제한 시간을 바꾸기 전에
  `docs/api-capacity.md` 의 lane 표를 함께 본다.
- prod 는 현재 `RQC_TEXT_ONLY_BETA=true` 라 재생할 소리 자체가 없다. 실사용 검증은 그 flag 를 끈
  뒤에만 가능하다.

## Related Tests

- `tests/routes/test_conversation_voice.py` — 매니페스트 형태, 파트의 `audio/wav`·헤더, 오류 코드
  표, 소유권 404, 오프닝 `turn_no` 0.
- `tests/services/test_voice_assets.py` — 배달 선별(`utterance`·`completed`·`stored`·seq 최신본),
  `pending` 판정, 바이트 상한, 전송 실패의 `VoiceUnavailable`.

## Related Documents

- [ADR-0007 S3 / CDN Media Key Structure](../decisions/ADR-0007-s3-media-key-structure.md) — signed URL
  미도입 근거.
- [ADR-0018 Character Voice Mapping](../decisions/ADR-0018-character-voice-id-uuid.md) — 이 소리를 만든
  api-svc `character.voice_id`(제품 voice-svc Voice UUID) 연결.
- [ADR-0020 Conversation Progression Ownership](../decisions/ADR-0020-conversation-progression-ownership.md)
  — `chat_stream_turn` 원장과 턴 소유권.
- [CONTRACT-0001](CONTRACT-0001-conversation-send-message.md) — 같은 통화 턴의 비스트림 폴백
  합성 규칙(`tts_client_id`).
- `docs/api-capacity.md` — 공유 lane 과 제한 시간.

## Open Questions

- 재생 호출이 opening 해석과 같은 짧은 lane 을 공유하는 것이 실부하에서 문제인지 계측하지 않았다.
  10초 제한이 1.5초짜리 opening 해석의 입장 대기를 늘릴 수 있다.
- 끼어들기로 취소된 턴은 voice-svc 에서 배달이 취소돼 404 다. "취소됨"과 "원래 없음"을 구분해
  줘야 하는지는 정해지지 않았다.
