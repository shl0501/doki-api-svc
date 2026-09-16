---
schema_version: "llmwiki-1.0"
id: "RAW-OPENING-VOICE-LINE-20260917-001"
type: "raw"
title: "The authored first line reaches the app over the voice line like every turn; the CDN mp3 chain is retired"
description: "chat-svc dispatches the pinned opening to voice-svc exactly like a generated turn, voice-svc serves a published WAV opening asset instead of synthesizing when voice_id and text match, and api-svc no longer resolves openingAssetId to a CDN audioUrl"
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
  - "opening"
  - "replay"
related_docs:
  - "../contracts/CONTRACT-0003-conversation-turn-voice-replay.md"
  - "../decisions/ADR-0007-s3-media-key-structure.md"
  - "2026-09-07-opening-audio-voice-svc-uuid.md"
  - "2026-09-07-opening-synthesis-publish-and-opening-asset-id.md"
  - "2026-09-10-call-speaker-toggle-and-voice-replay.md"
verification: "corroborated"
created_at: "2026-09-17"
updated_at: "2026-09-17"
ingested_into:
  - "../contracts/CONTRACT-0003-conversation-turn-voice-replay.md"
  - "../decisions/ADR-0007-s3-media-key-structure.md"
---
# The authored first line reaches the app over the voice line like every turn; the CDN mp3 chain is retired

## 계기 (2026-09-16)

영상통화 다시 듣기가 첫 마디에서 404(`VOICE_TURN_NOT_FOUND`)였다. 저작 첫 마디는 chat-svc 가 pin 된 대사를
DB 에서 커밋하고 voice-svc 로 발화를 보내지 않아 배달 원장(`tts_deliveries`)에 turn 0 이 없었고, 소리는
voice-svc 오프닝 발행 기록(CDN mp3)에만 있었다. 원장을 정본으로 쓰는 재생 경로와 CDN 파일로 트는 오프닝
경로가 갈라져 있던 것이 원인이다. 클라이언트 특례(파일 우선)로 막을 수도 있었지만 사슬을 하나로 접었다.

## 결정

- **첫 마디도 같은 창구.** chat-svc 는 pinned 오프닝을 처음 커밋한 요청(새 disposition `READY_PINNED`)에서
  다른 턴과 똑같이 `dispatch_voice` 로 `POST /tts/delivery/clients/:id/utterances` 를 부른다. 재전송
  (`READY_REPLAY`)은 보내지 않는다. 몸통은 그대로(`text`·`voice_id`·`trace`) — 힌트 필드 없음.
- **판별은 voice-svc 한 곳.** 접수마다 `(voice_id, 공백을 접은 문장)` 으로 `opening_assets` 의 published 행이
  가리키는 stored WAV 자산을 찾는다. 있으면 분류·합성 없이 그 저장본을 게이트웨이에 흘리고(cue 몸통
  `stored_asset_id`), 원장 행은 접수 때부터 `combined_asset_id` 로 그 자산을 가리킨다. 없으면 합성(안전한 miss).
- **mp3·CDN 공개 접두사·seed 잡 폐지.** 오프닝 자산은 다른 배달 저장본과 같은 WAV(`audio/wav`)다. 발행은
  기록뿐이고 객체를 옮기지 않는다. `GET /openings/:id` 는 `object_key` 를 내지 않는다.
- **콘텐츠는 소리를 참조하지 않는다.** chat-svc 챕터 정의의 정본은 `opening{text}`; `openingAssetId`/`audioRef`
  는 옛 리비전을 위해 읽되 버린다. output_ready 프레임에 음성 키가 없다.
- **api-svc 는 해석하지 않는다.** `OpeningAudioResolver`·`audioUrl` 덧씌우기·`opening_asset_id_of` 삭제.
  `sse.py` 는 옛 `openingAssetId` 를 공개 프레임에 옮기지 않는다. `VOICE_SERVICE_URL/TOKEN` 은 재생 경로만 쓴다.
- **WEB.** commit 효과의 `audioUrl` 파일 재생·다시 듣기의 오프닝 특례 삭제. 첫 마디는 회선이 붙어야 소리가
  난다(연결 화면이 회선을 세운 뒤 인계하므로 정상 경로는 이미 그렇다).

## 감수한 것

- 회선이 없는 진입(새로고침 직행·회선 실패)에서 첫 마디는 자막만 — 다른 턴과 같다.
- 발행본 문장과 챕터 `opening.text` 가 글자까지 같아야 저장본이 쓰인다. 다르면 매 통화 합성(과금)이다.
- 기존 발행본(mp3 자산·자산 없는 seed 행)은 조회에 잡히지 않는다 — voice-svc `ops:openings:reissue` 로
  WAV 자산을 다시 만들어 발행해야 한다. 그 전까지는 첫 마디가 매번 합성된다.
- iOS 는 같은 특례(파일 재생·파일 우선 다시 듣기)를 아직 들고 있다.
- 워커 실행 모드의 pinned 오프닝 발화는 미지원(배포는 inline).

## 저장소별 변경 (2026-09-17, 미커밋)

- voice-svc: `application/openings/authoring.mjs`(WAV), `openings/service.mjs`(`lookup`, 발행 기록만),
  `delivery/pull-dispatch.mjs`(발행본 분기), 새 `delivery/stored-asset-stream.mjs`, `postgres/opening-assets.mjs`
  (`findPublishedAsset`), `postgres/deliveries.mjs`(합본 자산 포함), `product.mjs`(스트림 라우트 분기·`object_key`
  삭제), mp3 인코더·seed 잡·seed 데이터 삭제, 계약 문서.
- chat-svc: `domain/turn_output.py`(`READY_PINNED`), 두 저장소의 `_synthesize_pinned_opening`,
  `application/inline_generation.py`(`_events` 에서 dispatch), `domain/chapter/definitions.py`·`content_cli/bump.py`
  (`opening{text}`), 문서.
- api-svc: `opening_audio.py` 삭제, `sse.py`·`conversation_stream.py`·`main.py`·`config.py` 정리, 테스트.
- frontend/WEB: `conversationStreamApi.ts`·`conversationTurnState.ts`·`useCallTurn.ts` 의 `audioUrl` 삭제.
