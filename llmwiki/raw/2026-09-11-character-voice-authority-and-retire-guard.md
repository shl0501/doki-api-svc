---
schema_version: "llmwiki-1.0"
id: "RAW-CHARACTER-VOICE-AUTHORITY-20260911-001"
type: "raw"
title: "Character voice_id authority after seeding and retire guard direction"
description: "User decision (2026-09-11): the seed bundle only provides a new character's initial voice_id and the api-svc DB is authoritative afterwards; Voice UUIDs are issued by backoffice voice-svc; retiring an in-use Voice should be blocked (not implemented)"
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
  - "seed"
  - "backoffice"
related_docs:
  - "../decisions/ADR-0018-character-voice-id-uuid.md"
  - "../contracts/CONTRACT-0003-conversation-turn-voice-replay.md"
verification: "corroborated"
created_at: "2026-09-11"
updated_at: "2026-09-11"
ingested_into:
  - "../decisions/ADR-0018-character-voice-id-uuid.md"
  - "../contracts/CONTRACT-0003-conversation-turn-voice-replay.md"
---
# Character voice_id authority after seeding and retire guard direction

이 문서는 2026-09-11 사용자 결정과 코드 확인 결과의 원문 근거다. ADR-0018과 CONTRACT-0003에 합성되었다.

## Raw Input

- 사용자 결정(값의 정본 표현 정정): 새 캐릭터의 처음 `voice_id`는 시드 번들 `data/seed/content.json`이 싣고, 이후 정본은 api-svc DB의 `character.voice_id`다. 운영자는 backoffice api-svc 어드민 `POST /api/v1/admin/characters`·`PATCH /api/v1/admin/characters/{character_id}`의 `voiceId`로 수정한다.
- 확인된 사실:
  - `scripts/seed.py` `load`는 `--replace`가 없으면 PK가 이미 있는 행을 내용 비교 없이 건너뛰고 없는 행만 넣는다. 그래서 어드민에서 바꾼 값은 배포로 덮이지 않는다. `--replace`는 시드 테이블을 비우므로 배포에 쓰지 않는다.
  - deployments 레포 `deployments/dev/api-svc.yaml`의 `seed` 잡이 배포마다 `python -m scripts.seed load`를 돌린다. 그 파일의 주석은 "있는 행은 내용 확인"이라고 적어 코드와 달랐다.
  - Voice UUID 발급자는 백오피스 voice-svc다(`voice-svc/backoffice/backend/store/pg-voices.mjs` `createVoice`의 `randomUUID()`). 제품 voice-svc는 발행된 Voice를 등록해 합성에 쓴다.
  - api-svc와 backoffice api-svc 어디에서도 제품 voice-svc `POST /voices/validate`를 호출하지 않는다. 존재 검증은 여전히 없다.
  - `character.voice_id`는 캐릭터당 하나이고 유일 제약이 없다. NULL이면 통화는 자막만 나온다.
- 사용자 결정(후속 방향, 미구현): 어떤 Voice를 쓰는 캐릭터가 있으면 백오피스 voice-svc가 그 Voice의 retire를 막고 캐릭터 목록을 알려 주어, 운영자가 api-svc 어드민에서 먼저 Voice를 바꾸게 한다.

## Agent Notes

- `event_type: decision`. ADR-0018의 "값의 정본은 시드 번들" 서술과 "voice-svc가 발급한" 서술을 정정했고, Open Questions의 시드 번들 갱신 절차를 해소로 기록했다. retire 차단은 결정된 방향이지만 구현 전이라 Open Questions에 남겼다.
- CONTRACT-0003 관련 문서 줄의 "voice-svc 음성 매핑"을 api-svc `character.voice_id` 연결로 고쳤다.
- 2026-09-08 raw의 "값의 정본은 시드 번들" 문장은 과거 원문이라 고치지 않았다.
- `docs/schema.sql`은 앞부분 ERD v2 DDL이 009 시점에 멈춰 옛 `voice` 표와 BIGINT `voice_id`를 보여 주므로 머리말에 주석만 더했다(재생성하지 않음).

## Required Follow-up

- 백오피스 voice-svc retire 차단 구현과 사용처 조회 경로 결정.
- `POST /voices/validate` 존재 검증 도입 여부 결정.
