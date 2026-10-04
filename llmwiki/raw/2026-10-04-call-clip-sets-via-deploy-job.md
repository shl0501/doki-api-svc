---
schema_version: "llmwiki-1.0"
id: "RAW-CALL-CLIPS-20261004-001"
type: "raw"
title: "Upload Call Clip Sets Like Shorts and Register the Emotion 51 Set"
description: "Request to upload generated call videos through the repository and deploy job instead of the admin API, and to prepare the server for the new 51-clip emotion set"
status: "archived"
source_layer: "raw"
event_type: "intent"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "character"
  - "clip"
  - "deploy"
related_docs:
  - "../decisions/ADR-0030-call-clip-sets-via-deploy-job.md"
verification: "corroborated"
created_at: "2026-10-04"
updated_at: "2026-10-04"
ingested_into:
  - "../decisions/ADR-0030-call-clip-sets-via-deploy-job.md"
---
# Upload Call Clip Sets Like Shorts and Register the Emotion 51 Set

## Raw Input

사용자는 통화 영상을 "쇼츠 올리듯이" 올리기로 정했다. 각 캐릭터의 통화 영상이 실제로 있는 곳에 올리고, image-pipeline 에 새로 정의한 감정 51편 세트(idle 2 + 미소 시작 35 + 무표정 시작 14)를 생성할 수 있게 정의·저장하라고 했다. 그 뒤 서버 쪽 준비(감정 목록·배포 잡)를 진행하라고 했다("ㄱ").

## Agent Notes

dev 의 통화 영상은 `cdn.dev.dokilabs.com/api-svc/characters/{id}/calls/{asset}/original.mp4` 에 있다(2026-10-04 실제 조회). 생성하는 맥은 dev DB·버킷에 쓸 권한이 없고 어드민(backoffice)은 배포되어 있지 않다. 새 세트의 이름 대부분은 `clip_taxonomy.USE_WHEN` 에 없어 그대로 올리면 자동 감정 선택에서 빠지고 특별 행동으로 분류된다.

## Required Follow-up

image-pipeline 에서 세트를 생성하고 `tools/export_call_clip_bundle.py` 로 묶음을 만들어 이 레포에 넣는다. good↔bad 상태 전환 규칙은 정의상 미정이다.
