---
schema_version: "llmwiki-1.0"
id: "RAW-CHARACTER-VOICE-UUID-20260908-001"
type: "raw"
title: "Drop the api-svc voice table; character.voice_id stores the voice-svc Voice UUID"
description: "User decision (2026-09-08): retire the 1:1 placeholder voice table and its legacy voice_set column, store the voice-svc Voice UUID directly on character.voice_id (nullable = subtitles-only calls), and rename the chat-svc session pin key voiceSet to voiceId"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "character"
  - "voice-svc"
  - "chat-svc"
  - "schema"
related_docs:
  - "../decisions/ADR-0018-character-voice-id-uuid.md"
  - "../decisions/ADR-0020-conversation-progression-ownership.md"
verification: "corroborated"
created_at: "2026-09-08"
updated_at: "2026-09-08"
ingested_into:
  - "../decisions/ADR-0018-character-voice-id-uuid.md"
---
# Drop the api-svc voice table; character.voice_id stores the voice-svc Voice UUID

이 문서는 2026-09-08 결정의 원문 근거다. ADR-0018에 합성되었다.

## Raw Input

- 사용자 질문: "api-svc의 voice가 voice_id면 되는 거 아니야?" — `voice` 표를 없애고 `character.voice_id`에 voice-svc Voice UUID를 직접 두자는 결정.
- 조사로 확인된 사실:
  - `voice` 표는 `id`·`description`·`voice_set` 세 컬럼뿐이고, 캐릭터마다 자리표시자 행이 1:1로 붙는다(backoffice `create_character`가 "{handle} default voice"를 자동 생성). 시드 8행은 전부 같은 UUID `61a12029-bc92-4753-97b5-1eb3c71b962c`를 들고 `id=1`은 고아다.
  - 런타임 소비자는 `chat_svc._voice_set_for`(세션 오픈 때 UUID 조회) 하나뿐이다. 공개 API 응답·요청 어디에도 `voice`/`voiceSet`이 노출되지 않는다.
  - 값은 2026-09-02 컷오버 이후 voice-svc Voice UUID이며 chat-svc는 이를 run에 pin해 발화 접수의 `voice_id`로 나른다. NULL이면 자막 폴백.
- 결정 사항:
  - 컬럼 이름은 `voice_id` 그대로, 타입 `sa.Uuid(as_uuid=True)`, nullable. FK 없음(voice-svc는 다른 DB).
  - 세션 오픈 키 `voiceSet` → `voiceId`. chat-svc가 두 이름을 모두 받는 expand 커밋을 먼저 배포한 뒤 api-svc를 배포하고, 그 다음 chat-svc가 폴백을 지운다.
  - 마이그레이션 060은 `voice.voice_set`이 UUID 모양인 행만 백필하고 나머지는 NULL로 둔다. downgrade는 모양만 되살린다.
  - 값의 정본은 시드 번들(`data/seed/content.json`)이며 `character` 블록에 UUID 문자열로 실린다.

## Agent Notes

- `event_type: decision`. 기존 wiki에 `voice` 표나 `voiceSet`을 다루는 문서가 없어 충돌은 없다.
- ADR-0003(ERD v2)·`docs/erd.html`·`docs/erd-diagram.html`의 `voice` 표 서술은 이번 변경으로 삭제 대상이 됐다. `docs/schema.sql`은 009 시점에 멈춘 참조 문서라 손대지 않았다.
- 같은 사이클에서 voice-svc가 `matching` 감사 객체와 `tts_audio_assets.voice_set` 컬럼을 지웠고, chat-svc가 `chapter_runs.voice_set`을 `voice_id`로 rename했다(각 저장소 커밋 참조).

## Required Follow-up

- 캐릭터별 Voice가 발행되면 시드 번들의 `character.voice_id` 값을 캐릭터별로 나눈다.
- backoffice가 `voiceId` 존재 검증을 voice-svc `POST /voices/validate`로 할지는 별도 과제다.
