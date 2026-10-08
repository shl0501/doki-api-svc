---
schema_version: "llmwiki-1.0"
id: "ADR-0030"
type: "decision"
title: "Call Clip Sets via Repository Bundle and Deploy Job"
description: "Register generated call clip sets from a repository manifest in a deploy job, version them by generation, retire the previous generation on promotion, and teach the clip taxonomy the emotion 51 names"
status: "draft"
owners:
  - "TBD"
tags:
  - "character"
  - "clip"
  - "deploy"
applies_to:
  - "scripts/load_call_clips.py"
  - "data/call_clips.json"
  - "deploy/roles.yaml"
  - "Dockerfile"
  - "app/services/character/clip_taxonomy.py"
  - "app/services/character/clip_picker.py"
  - "app/models/character/character_clip.py"
  - "alembic/versions/110_clip_pick_guide.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-10-04-call-clip-sets-via-deploy-job.md"
  - kind: "test"
    path: "tests/test_load_call_clips.py"
  - kind: "test"
    path: "tests/test_clip_taxonomy_emotion51.py"
related_docs:
  - "ADR-0029-character-profile-card-and-content-locale.md"
  - "../raw/2026-10-04-call-clip-sets-via-deploy-job.md"
verification: "corroborated"
created_at: "2026-10-04"
updated_at: "2026-10-04"
---
# Context

통화 영상은 생성 파이프라인(image-pipeline)이 어드민 API 로 한 편씩 등록해 왔다. 어드민은 2026-09-01 에 backoffice 로 분리됐고 배포되어 있지 않으며, 생성하는 맥은 dev DB·버킷에 직접 쓸 수 없다. 쇼츠·게시물은 이미 레포 묶음과 배포 잡(`content-media`)으로 올린다. 새 감정 51편 세트는 이름 규칙(`{감정}_{시작표정}[_2|_3|_strong]`)이 8월 세트와 달라 감정 분류가 읽지 못한다.

# Decision

## Bundle and Job

image-pipeline 의 `tools/export_call_clip_bundle.py` 가 영상을 압축하고(idle 은 20초 왕복본) `data/call_clip_uploads/<캐릭터>/s<단계>/<세대>/` 와 `data/call_clips.json` 에 넣는다. 배포 잡 `call-clips`(`scripts.load_call_clips`)가 세트마다 S3 에 올리고 기존 `register_clip` 으로 media·file_store·character_clip·slot·trigger 를 만든다. (캐릭터, clip_key, 단계, 세대)가 같으면 갱신이라 멱등이다. 그 환경에 없는 캐릭터·단계는 건너뛴다.

S3 키는 기존 규칙에 세대를 붙인 `api-svc/characters/{id}/calls/[s{단계}__]{clip_key}__{세대}/original.mp4` 다. 같은 clip_key 를 덮으면 CDN 1년 캐시 때문에 앱에 옛 영상이 남으므로 덮지 않는다. 파일은 레포에서 지워도 S3 에 이미 있으면 통과한다 — 레포가 무거워지지 않게 반영 확인 뒤 지운다.

> ⚠️ Contradiction: 이 문서가 말하는 폴더 이름 규칙은 2026-10-08 이후 새로 올리는 파일에 적용되지 않는다. [ADR-0032](ADR-0032-signed-media-urls-and-access-class-keys.md)로 객체 키가 무작위 자산 id 가 됐고, 여기 적힌 문자열(`…/calls/[s{단계}__]{clip_key}__{세대}/original.mp4`)은 키가 아니라 적재 도구가 "이미 올렸나"를 판별하는 값(`file_store.source_ref`)으로만 남았다. 판별은 S3 존재 여부가 아니라 그 값을 가진 DB 행이다. `asset_id_for` 는 삭제됐다.

## Draft, Live and Retire

세트는 `draft` 로 들어간다. `live` 로 바꿔 배포하면 같은 캐릭터·단계의 다른 세대 live 클립 중 idle·reaction·followup 슬롯을 가진 것을 `retired` 로 내리고 `meta.retired_by` 에 세트를 남긴다. speaking·action 은 새 세트에 없어 남긴다. 다시 `draft` 로 돌리면 그 세트가 내린 클립만 live 로 되살린다. 대기 영상 없는 세트는 옛 세트를 내릴 수 없다(목록 검증).

## Emotion Names

`clip_taxonomy.USE_WHEN` 에 새 감정 20종과 강한 버전 3종(`amused_strong`·`surprised_strong`·`sad_strong`)의 "언제 쓰는지"를 더했다. 문구는 image-pipeline `motion_clips/emotion_definition.json` 의 정의·원인·구분에서 옮겼다. `base_key` 가 변형 번호(`_2`·`_3`)를 떼고 강한 버전은 `_strong` 을 남긴다. 8월 세트 이름의 분류는 바뀌지 않는다. 클립 선택 모델이 실패할 때의 보수 규칙에도 새 이름을 더했다.

## Per-clip Pick Guide (110)

캐릭터·단계마다 쓰는 영상 세트가 달라 같은 이름이라도 연기가 다르고, 세트에만 있는 이름은 공용 문구에 없다. `character_clip.use_when`(고르는 AI 가 읽는 "언제 쓰는지")과 `pick_role`(`emotion`·`special`)을 클립 행에 둔다. 비어 있으면 예전처럼 `clip_taxonomy` 의 이름 기반 판정과 공용 문구로 떨어진다. idle·speaking 은 행 값과 무관하게 구조 부품이다. 두 값은 `call-clips` 잡이 목록에서 싣고, 목록은 image-pipeline 이 세트 정의로 채운다. 캐릭터·단계마다 다르게 쓰려면 image-pipeline 의 `motion_clips/use_when_<캐릭터>_s<단계>.json` 으로 덮는다. 응답 스키마에는 없어 앱으로 나가지 않는다.

# Consequences

- 생성과 dev 반영 사이에 PR 과 배포가 끼어 즉시 반영되지 않는다. 대신 검수 전에 앱에 나가지 않는다.
- 한 세트가 약 160MB 다. 한 번에 1~2세트씩 올리고 반영 확인 뒤 파일을 지운다(git 이력에는 남는다).
- good↔bad 상태 전환은 정의되지 않았다. 감정 선택은 무드로 후보를 좁히지 않으므로 미소 대기 중에 무표정 시작 영상이 고를 수 있다. 앱은 고른 클립의 무드로 다음 대기 영상을 잇는다.

# Verification

목록 검증, 등록 필드·슬롯·트리거, live 공개 시 내릴 것과 남길 것, draft 되돌리기, 없는 단계 건너뛰기를 테스트한다. 새 49편 이름이 모두 감정 후보로 분류되고 변형·강한 버전이 맞게 읽히는지, 8월 이름이 그대로인지 검사한다.
