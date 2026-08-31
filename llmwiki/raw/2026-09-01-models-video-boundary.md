---
schema_version: "llmwiki-1.0"
id: "RAW-MODELS-VIDEO-BOUNDARY-20260901-001"
type: "raw"
title: "models/video dissolved — catalog models to character/, session record to chatting/"
description: "models/video mixed a legacy call-video catalog with a call-session record; user decided to move files in api-svc and backoffice together, dissolving the directory"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "pending"
owners:
  - "johnhuh619"
tags:
  - "models"
  - "layering"
  - "video"
related_docs:
  - "../decisions/ADR-0006-pragmatic-layered.md"
  - "../decisions/ADR-0012-call-video-play-type.md"
verification: "corroborated"
created_at: "2026-09-01"
updated_at: "2026-09-01"
ingested_into: []
---
# models/video dissolved — catalog models to character/, session record to chatting/

이 문서는 아직 wiki에 합성되지 않은 원문 근거다.

## Raw Input

2026-09-01 구조 검토에서 `app/models/video/`의 경계 문제를 확인했다:

- `character_video.py` + `character_video_trigger.py`는 레거시 통화 영상 카탈로그다. 구조적으로 동일한 쌍인 `character_clip.py` + `character_clip_trigger.py`(후속 설계)는 `models/character/`에 있어 분류 기준이 없었다. `/call-videos`와 `/call-clips` 라우트가 공존하며, `CharacterVideo`의 런타임 참조처는 `services/character/video.py` 하나다.
- `video_chatting.py`는 이름과 달리 영상 자산이 아니라 **통화 세션 레코드**다(member_character/mission_stage/mission_cleared). `services/conversation/service.py`, `services/member/guest_limits.py`와 member·member_character·chatting_history·character 모델 relationship이 참조한다.

처음에는 backoffice가 동일 모델 트리 복제본을 갖고 있어(한쪽만 옮기면 두 트리 구조가 갈라짐) 이동을 보류하고 docstring 문서화만 했으나, **사용자가 양 트리 동시 이동을 지시**해 같은 날 실행했다:

- `character_video.py`·`character_video_trigger.py` → `app/models/character/` (clip 계열과 정렬)
- `video_chatting.py` → `app/models/chatting/`
- `app/models/video/` 디렉터리 소멸. 테이블명은 `__tablename__` 문자열이라 Alembic·DDL 무영향.
- api-svc와 backoffice의 `backoffice/api-svc` 트리에 동일하게 적용.

## Agent Notes

- `event_type: decision` — 이동 보류 결정이 같은 날 사용자 지시로 뒤집혀 실행됨. import 경로 치환은 api-svc 기준 14파일(models 8, services 3, tests 3) + `app/models/__init__.py`. ADR-0012·ADR-0015의 source path도 새 경로로 갱신.
- 두 트리의 파일 구조가 계속 같이 움직여야 한다는 제약은 유효하다 — 이후 모델 파일을 옮기거나 추가할 때 양쪽 동시 반영.

## Required Follow-up

- ADR-0012(call video play type)의 applies_to 경로가 새 위치를 가리키는지 확인 (갱신 완료)
- synthesis 필요 여부 판단 후 `synthesis_status`와 `ingested_into` 갱신
