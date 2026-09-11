---
schema_version: "llmwiki-1.0"
id: "RAW-VOICE-CHARACTER-LOOKUP-20260911-001"
type: "raw"
title: "Voice usage lookup contract for the backoffice voice-svc retire guard"
description: "User-approved contract (2026-09-11): backoffice api-svc GET /api/v1/admin/voices/{voice_id}/characters lists characters whose voice_id equals the Voice UUID; backoffice voice-svc blocks retire when the list is non-empty or the call fails"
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
  - "backoffice"
  - "contract"
related_docs:
  - "../decisions/ADR-0018-character-voice-id-uuid.md"
  - "2026-09-11-character-voice-authority-and-retire-guard.md"
verification: "corroborated"
created_at: "2026-09-11"
updated_at: "2026-09-11"
ingested_into:
  - "../decisions/ADR-0018-character-voice-id-uuid.md"
---
# Voice usage lookup contract for the backoffice voice-svc retire guard

이 문서는 2026-09-11 사용자가 승인한 사용처 조회 계약의 원문 근거다. ADR-0018에 합성되었다.

## Raw Input

- 사용자 승인 계약: 백오피스 voice-svc가 Voice를 retire하기 전에 사용처를 묻는 경로는 backoffice api-svc의 `GET /api/v1/admin/voices/{voice_id}/characters`다. 기존 어드민 라우터(`/api/v1/admin`)에 둔다.
- 인증: 기존 `require_admin` 의존성, 즉 `Authorization: Bearer <admin JWT>`. 토큰이 없거나 틀리면 401. chat-svc가 `API_SVC_ADMIN_TOKEN`으로 쓰는 것과 같은 방식의 자격이다.
- `voice_id`는 UUID 경로 파라미터이고 UUID가 아니면 422(FastAPI 검증)다.
- 200 본문: `{"items": [{"id": <int>, "name": <str>, "handle": <str>}]}`. `character.voice_id`가 그 UUID인 캐릭터 전부를 활성 여부와 무관하게 `id` 오름차순으로 돌려준다. `items`가 비면 사용 중이 아니다. 무거운 캐릭터 목록 경로(단계·chat-ready 계산)를 재사용하지 않고 id·name·handle만 고르는 SELECT 한 번으로 처리한다.
- 호출자 규칙(fail-closed): `items`가 비어 있지 않거나 호출이 실패하면 백오피스 voice-svc는 retire를 막고, 운영자에게 api-svc 어드민에서 캐릭터의 `voiceId`를 먼저 바꾸라고 안내한다. 호출자 구현은 별도 세션 작업이다.
- 구현 상태: backoffice 레포 `feat/voice-character-lookup` 브랜치의 `api-svc/`에 테스트 우선으로 구현했고 아직 병합되지 않았다.

## Agent Notes

- `event_type: decision`. 2026-09-11 앞선 raw가 열어 둔 "사용처를 어떤 경로로 조회할지" 질문을 해소하는 계약이라 ADR-0018 Decision에 경로를 적고 Open Questions를 갱신했다.
- `name`·`handle` 컬럼은 nullable이라 어드민 생성 전의 옛 행이면 null이 올 수 있다. 백오피스 구현 스키마는 `str | None`으로 받았다.
- `POST /voices/validate` 존재 검증 도입 여부는 이번 계약에 포함되지 않아 열린 질문으로 남는다.

## Required Follow-up

- backoffice `feat/voice-character-lookup` 병합 여부 확인 후 ADR-0018의 "미병합" 서술 갱신.
- 백오피스 voice-svc retire 가드(호출자) 구현 확인.
- `POST /voices/validate` 존재 검증 도입 여부 결정.
