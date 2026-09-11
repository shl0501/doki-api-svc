---
schema_version: "llmwiki-1.0"
id: "RAW-CALL-VOICE-REPLAY-20260910-001"
type: "raw"
title: "Client-side call speaker mute and turn voice replay relayed from voice-svc stored assets"
description: "The call speaker toggle mutes playback on the client only while the server keeps synthesizing, and a committed stream turn is replayed by relaying voice-svc delivery assets as audio/wav under the caller's Bearer instead of introducing signed URLs"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "johnhuh619"
tags:
  - "chat-stream"
  - "voice-svc"
  - "call"
  - "replay"
related_docs:
  - "../contracts/CONTRACT-0003-conversation-turn-voice-replay.md"
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
  - "../decisions/ADR-0007-s3-media-key-structure.md"
  - "../decisions/ADR-0018-character-voice-id-uuid.md"
verification: "corroborated"
created_at: "2026-09-10"
updated_at: "2026-09-10"
ingested_into:
  - "../contracts/CONTRACT-0003-conversation-turn-voice-replay.md"
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
---
# Client-side call speaker mute and turn voice replay relayed from voice-svc stored assets

이 문서는 2026-09-10 통화 음성 두 기능(스피커 토글, 턴 다시 듣기)의 원문 근거다.
CONTRACT-0003 과 CONTRACT-0001 에 합성되었다.

## Raw Input

사용자 결정:

- **스피커 토글은 클라이언트 음소거 전용이다.** 회선 소리는 Gain 으로 죽이고 파일 재생은
  `muted` 로 둔다. 서버의 합성·발송·원장 기록은 스피커 상태와 무관하게 그대로다 — 그래서
  스피커를 꺼 둔 동안 지나간 대사도 나중에 다시 듣기가 된다. 서버에 opt-out 필드는 두지 않는다.
  (합성을 막는 `audio_enabled` opt-out 필드를 같은 날 검토했으나, 다시 듣기 자산이 남으려면
  합성이 언제나 일어나야 하므로 2026-09-10 기각했다.)
- **다시 듣기의 원본은 voice-svc 배달 원장에 저장된 자산이다.** 통화 중 소리는 WebRTC 회선으로
  지나가고 남지 않으므로 화면이 보관하는 사본은 정본이 될 수 없다.
- **웹 선행, iOS 후속.** 스피커 토글과 다시 듣기는 WEB 에 먼저 넣고 iOS 는 뒤따른다.
  그동안은 웹 전용 화면이라 패리티 예외로 기록한다.
- **토글 기본값은 ON 이고 통화 단위다.** 저장하지 않는다 — 다음 통화는 다시 켜진 상태로 시작한다.

설계 결정:

- **signed URL 을 만들지 않는다.** ADR-0007 이 미룬 CloudFront signed URL 대신, 인증된 요청이
  바이트를 직접 중계한다. 유출될 URL 자체가 생기지 않고 소유권 검사도 한 자리에서 끝난다.
- **매니페스트 + 파트 두 엔드포인트로 나눈다.** chat-svc 의 `RQC_TTS_DISPATCH_MODE=sentence` 는
  한 턴에 배달을 N 개 만든다. 지금 모든 환경이 `utterance` 로 고정돼 있어도 계약을 1개 자산으로
  못박지 않는다.
- **바이트는 stream 이 아니라 버퍼로 받고 16 MiB 상한을 둔다.** 짧은 lane 의 용량 permit 을
  긴 응답 본문이 잡고 있지 않게 하려는 것이다. 상한을 넘으면 `VoiceUnavailable` 이다.
- **오프닝과 달리 실패를 강등하지 않는다.** `OpeningAudioResolver` 는 실패를 `audioUrl: null`
  자막 폴백으로 삼키지만, 재생은 소리가 요청의 전부라 503 으로 올려 앱이 다시 시도하게 한다.
- 소유권 404 는 `resolve_owned_turn` 하나로 모은다(`conversation_stream._owned_turn` 과 공용).
  없는 턴과 남의 턴을 같은 404 로 답한다 — 구분해 주면 턴 id 로 존재 여부를 캐물을 수 있다.
- 오프닝이 `turn_no` 0 을 커밋하므로 준비 여부는 `committed_turn_no is None` 으로 판정한다.
  참·거짓으로 보면 첫 마디가 영원히 "아직"이 된다.
- 재생 라우트는 `chat_stream_enabled` 게이트를 쓰지 않는다. 턴 행 자체가 스트리밍이 돌았을 때만
  생기므로 게이트가 중복이다.

용량 note:

- 재생 호출(`lookup` + `read_asset`)은 `CHAT_REST_SHORT_CONCURRENCY` 예약분과
  `CHAT_REST_HTTP_MAX_CONNECTIONS` 연결 풀을 opening UUID 해석과 **공유한다**.
- 재생의 `voice_asset_timeout_seconds` 기본값 10초는 opening resolver 의 1.5초보다 훨씬 길다.
  같은 예약분을 쓰므로 재생이 몰리면 opening 해석의 입장 대기가 늘어난다.

## Agent Notes

- api-svc 변경: `app/api/routes/conversation_voice.py`(매니페스트·파트 라우트, `conversation_stream.router`
  뒤에 등록), `app/services/conversation_voice/voice_assets.py`(`VoiceDeliveryClient` — voice-svc
  `GET /api/v1/tts/deliveries` 에서 `kind == "utterance"` 만 보고 `completed` + `combined_asset_id`
  가 `stored` 인 것을 seq 별 최신본으로 고름, `GET /api/v1/tts/assets/{id}/content` 로 본문),
  `app/services/chat_stream/context.py::resolve_owned_turn`,
  `app/main.py` 의 `app.state.voice_delivery_client`, 설정 3종(`voice_asset_timeout_seconds`
  10.0 · `voice_asset_max_bytes` 16 MiB · `voice_replay_cache_seconds` 3600).
  스피커 토글은 클라이언트 전용이라 요청 스키마와 합성 경로는 손대지 않았다.
- 테스트: `tests/routes/test_conversation_voice.py`, `tests/services/test_voice_assets.py`.
- WEB 변경(별 저장소): 통화 화면 스피커 토글, `src/call/useVoiceReplay.ts`,
  `src/domain/callTurnVoice.ts`, `src/api/callVoiceApi.ts`. README §5·§6·§7 에 기록했다.
- 알려진 한계: 재생 오디오는 WebAudio 그래프 밖이라 립싱크 클립이 붙지 않는다. 끼어들기로 취소된
  턴은 voice-svc 에서 배달이 취소돼 404 다. prod 는 현재 `RQC_TEXT_ONLY_BETA=true` 라 재생할
  소리 자체가 없다.

## Observed Wiki Drift

- CONTRACT-0001 의 요청 예시에 `tts_client_id` 와 `stage` 가 빠져 있고, 응답 예시에 `audio_url`
  이 빠져 있다. 이번 작업과 무관하게 먼저 있던 drift이며, 같은 문서의 Stable Behavior 에
  코드 기준으로 사실대로 채웠다.

## Required Follow-up

- iOS 의 스피커 토글·다시 듣기 이식(사용자 결정: 후속).
- prod 에서 `RQC_TEXT_ONLY_BETA` 를 끄기 전에는 재생 경로를 실사용으로 확인할 수 없다.
- 재생 호출이 opening 해석과 같은 짧은 lane 을 쓰는 것이 실부하에서 문제인지 계측이 필요하다.
