---
schema_version: "llmwiki-1.0"
id: "RAW-OPENING-SYNTHESIS-PUBLISH-20260907-001"
type: "raw"
title: "Opening audio is produced by the regular TTS pipeline and published; chat-svc names the reference openingAssetId"
description: "Follow-up to D2: voice-svc makes opening mp3s with POST /tts/openings (same synthesis path as evaluation, source=opening) and publishes them via backoffice PUT /openings/:id/publish; opening_assets becomes a publication record (id·asset_id·character_ref·label·status); chat-svc renames the content field audioRef → openingAssetId and api-svc reads both names during the transition"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "johnhuh619"
tags:
  - "chat-stream"
  - "opening"
  - "voice-svc"
  - "media-key"
related_docs:
  - "../decisions/ADR-0007-s3-media-key-structure.md"
  - "2026-09-07-opening-audio-voice-svc-uuid.md"
verification: "corroborated"
created_at: "2026-09-07"
updated_at: "2026-09-07"
ingested_into:
  - "../decisions/ADR-0007-s3-media-key-structure.md"
---
# Opening audio is produced by the regular TTS pipeline and published; chat-svc names the reference openingAssetId

이 문서는 2026-09-07 D2 후속 결정의 원문 근거다. ADR-0007에 합성되었다.

## Raw Input

- 사용자 판단: 오프닝은 사용자에 종속되지 않은 **캐릭터 단위 합성 요청 하나**다. 제작 흐름이 일반 발화와
  다를 이유가 없고, 오프닝 참조·발행만 부가 처리다. 전달(앱이 CDN `audioUrl` 파일 재생)은 그대로 둔다 —
  일반 턴은 WebRTC 회선, 오프닝은 회선이 서기 전에도 재생돼야 하는 파일.
- 사용자 결정: `opening_assets` 는 합성 자산(`tts_audio_assets`)을 참조하는 발행 기록으로 줄인다
  (`id·character_ref·label·asset_id·status·시각`; content_type·bytes·sha256 은 자산 행이, object_key 는
  id 에서 계산). chat-svc 참조 이름은 `audioRef` → `openingAssetId` — 무슨 값인지 이름에 드러나게.
  트리거는 voice-svc API 만(백오피스 연결은 후속).
- 근거: D2 때 "tts_audio_assets 는 워커에 묶여 있으니 새 표"라고 한 것은 저장 형태와 제작 경로를 섞은
  판단이었다. 캡처→spool→업로드 파이프라인은 source 에 무관하고, evaluation 이 이미 "mp3 하나 합성+캡처"를
  한다. 빠져 있던 것은 "stored → 공개 접두사 승격" 단계 하나였다.

## Agent Notes

- voice-svc: 0007(`tts_audio_assets.source` 에 `opening`, `opening_assets.asset_id` + object_key·content_type·
  bytes·sha256 drop), `POST /api/v1/tts/openings`(제품 면, evaluation 과 같은 몸통·같은 Fish 1회, 오디오 없이
  `asset_id`·`text` 기록), backoffice `PUT /api/v1/backoffice/openings/:opening_id/publish {asset_id,
  character_ref, label}`(stored 검증 → CopyObject → 같은 자리 published 은퇴 + 기록) · `POST …/retire`.
  seed(15행)는 API 발행이 우선하도록 완화. `GET /api/v1/openings/:id` 응답은 `status`·`object_key`(계산) 유지,
  bytes·sha256·content_type 제거, `asset_id` 추가.
- api-svc: `sse.py` 가 `openingAssetId` 를 정본으로 읽고 `audioRef` 는 전환기 폴백(`opening_asset_id_of`).
  리졸버는 `status`·`object_key` 만 보므로 voice-svc 응답 축소에 무변경. **api-svc 를 chat-svc 보다 먼저 배포.**
- chat-svc: `chapterDefinition.opening{text, openingAssetId}`(파서는 옛 리비전·pin 스냅샷용 `audioRef` 도 읽음),
  `bump --opening` 은 새 이름만, output_ready 프레임 키 `openingAssetId`, 활성 15 챕터 bump 재발급.
- 문장 역추적: `tts_audio_assets.text`(0002 컬럼)에 실제 합성 문장을 남긴다 — chat-svc `opening.text`(자막)와
  대조하는 근거.

## Required Follow-up

- (완료 2026-09-07, e2192ba) chat-svc 4c968fff dev 배포·게스트 opening:stream 에서 `openingAssetId` 확인 뒤 api-svc `audioRef` 폴백 제거.
- 백오피스 backend 클라이언트에 openings 메서드·UI. legacy seed 15행을 합성 자산으로 재제작(재발행=새 UUID).
