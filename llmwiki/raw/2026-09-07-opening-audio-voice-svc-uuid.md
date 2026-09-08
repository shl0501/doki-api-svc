---
schema_version: "llmwiki-1.0"
id: "RAW-OPENING-AUDIO-VOICE-SVC-20260907-001"
type: "raw"
title: "Authored opening audio moved to voice-svc ownership; audioRef becomes an opening asset UUID"
description: "D2 (infra v3/006): the 15 turn-0 mp3s become voice-svc opening_assets under the CDN-public sub-prefix voice-svc/public/openings/<uuid>.mp3; api-svc resolves the chat-svc audioRef UUID via voice-svc GET /api/v1/openings/:id and degrades to audioUrl null on any failure"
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
verification: "corroborated"
created_at: "2026-09-07"
updated_at: "2026-09-07"
ingested_into:
  - "../decisions/ADR-0007-s3-media-key-structure.md"
---
# Authored opening audio moved to voice-svc ownership; audioRef becomes an opening asset UUID

이 문서는 2026-09-07 D2 결정의 원문 근거다. ADR-0007에 합성되었다.

## Raw Input

- 사용자 결정: 저작 오프닝(turn 0) mp3 15개를 voice-svc 자산으로 옮긴다. 방식은 A — voice-svc `opening_assets`
  원장(0006)이 고정 UUID로 행을 갖고, 객체는 CDN 공개 하위 접두사 `voice-svc/public/openings/<uuid>.mp3`에
  두며, infra 버킷 정책 Resource에 `voice-svc/public/*`만 추가한다. 앱은 변경 없음.
- 기각: voice-svc content 프록시를 앱이 직접 받는 안(외부 노출·공용 토큰·Range 없음), 오프닝을 TTS 회선으로
  통일하는 안(회선 없는 파일 폴백 소멸).
- 근거 사실: 2026-09-07 버킷 통합 때 오프닝 mp3는 `api-svc/characters/<id>/openings/`로 "기계적 이동"만 했고
  api-svc에 그 객체의 행이 없어 v3/006 규칙 2(접두사 = 메타데이터 소유 서비스)에 어긋나 있었다.
- 통화 'ready' 판정은 서버 통화 행(`callApi.start`)이지 회선이 아니다. 오프닝 요청은 회선을 최대 2초만 기다린다.

## Agent Notes

- api-svc 변경: `app/services/chat_stream/opening_audio.py`(`OpeningAudioResolver` — voice-svc
  `GET /api/v1/openings/:id` → `object_key` → `public_url`, 성공 프로세스 캐시·실패 30초 음성 캐시·single-flight,
  어떤 실패도 `audioUrl: null`), `sse.py`(`_resolve_audio_ref`는 UUID면 null 자리, 옛 키면 동기 조립;
  `opening_asset_id_of`·`with_audio_url`), `conversation_stream.py`(첫 프레임 `_prepare_post_stream`과 재수신
  `_relay_frames` 둘 다 `resolve_frame_audio`). 설정 `VOICE_SERVICE_URL`(roles.yaml `${infra.endpoints.voice}`)·
  `VOICE_SERVICE_TOKEN`(.env)·`VOICE_SERVICE_TIMEOUT_SECONDS`·`OPENING_AUDIO_NEGATIVE_CACHE_SECONDS`.
- 전환기: chat-svc의 pin된 run 스냅샷과 과거 리비전이 옛 키 모양을 들고 있어 api-svc는 두 모양을 다 받는다.
  옛 run이 소멸하고 옛 객체를 지우면 옛 분기를 제거한다(후속).
- 롤아웃 순서: 객체 복사(사람) → 버킷 정책 apply(사람) → voice-svc 푸시 → api-svc 푸시 → chat-svc 푸시.
  api-svc를 chat-svc보다 먼저 배포해야 UUID 오프닝이 자막만으로 떨어지지 않는다.

## Required Follow-up

- (완료 2026-09-07) 사용자 결정 "옛 run은 폐기"로 옛 키 분기 제거·옛 객체 삭제·ADR-0007 전환기 문장 삭제.
- 백오피스 신규 오프닝 발행 엔드포인트(voice-svc)는 별건 — 지금은 seed만 행을 만든다.
