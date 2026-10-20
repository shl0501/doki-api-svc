---
schema_version: "llmwiki-1.0"
id: "RAW-CHARACTERS-NEW-ENV-20261020-001"
type: "raw"
title: "Characters Registered by Migration Missing in a New Environment"
description: "Root cause of Jung Daon missing in prod: migration registration skips empty databases and the seed bundle predated her"
status: "archived"
source_layer: "raw"
event_type: "root_cause"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "llmwiki"
  - "raw"
  - "character"
  - "deploy"
related_docs:
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
  - "../decisions/ADR-0032-signed-media-urls-and-access-class-keys.md"
verification: "corroborated"
created_at: "2026-10-20"
updated_at: "2026-10-20"
ingested_into:
  - "../decisions/ADR-0033-character-registration-via-deploy-job.md"
---
# Characters Registered by Migration Missing in a New Environment

## Raw Input

사용자 보고(2026-10-20): "dev 환경의 미디어 파일들이 prod 환경에 동기화 안 된다."

조사 결과:

- 두 환경 버킷 키 목록을 대조하면 dev 에만 7,349개, prod 에만 777개다. 키에 무작위 자산 id 가 들어가므로(ADR-0032) 같은 파일도 환경마다 키가 다르다. prod 에만 있는 663개(10-18)는 prod 배포 잡이 같은 레포 콘텐츠를 자기 키로 올린 것이다. 키 대조로는 빠진 것을 셀 수 없다.
- dev 에만 있는 것의 대부분은 옛 구조 키(`api-svc/characters/…`), TTS 캐시, voice-svc 런타임 녹음이다.
- 실제로 빠진 것은 정다온이다. `GET /api/v1/characters/13` 이 dev 200, prod 404 였다.
- 원인: 139 는 "character 표가 비어 있으면 등록하지 않는다"(ADR-0029). prod 첫 배포는 빈 DB 에 migrate → seed 순서라 139 가 건너뛰었고 다시 돌지 않는다. 그 뒤 들어간 시드 묶음은 10-12 추출이라 정다온(10-14)이 없다. 캐릭터 행이 없으니 `call-clips`·`character-media` 잡도 정다온 항목을 "캐릭터 없음"으로 건너뛰었다.
- 사용자 결정: dev 데이터를 prod 로 복제하지 않는다. 각 환경이 레포 파일과 배포 잡으로 만든다는 기존 모델을 유지하고, 캐릭터 등록을 그 모델에 넣는다.

## Agent Notes

- ADR-0029 의 "새 환경에는 다음 시드 묶음에 실려 온다"는 가정은 묶음을 다시 뽑기 전에 환경이 생기면 깨진다. 묶음 재추출에 기대지 않는 경로가 필요했다.
- 145(`call.video_rate`)처럼 캐릭터를 이름으로 찾는 마이그레이션은 prod 에서 정다온보다 먼저 돈다. 정다온의 배속 값은 prod 에 들어가지 않는다(후속).

## Required Follow-up

- ADR-0033 에 합성했다.
