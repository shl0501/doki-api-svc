---
schema_version: "llmwiki-1.0"
id: "ADR-0033"
type: "decision"
title: "Character Registration via Repository Definition and Deploy Job"
description: "Register characters added after the seed bundle from repository definitions in a deploy job that runs after seed, instead of migrations that skip empty databases"
status: "draft"
owners:
  - "TBD"
tags:
  - "character"
  - "deploy"
  - "seed"
applies_to:
  - "scripts/load_characters.py"
  - "data/characters"
  - "deploy/roles.yaml"
  - "Dockerfile"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-10-20-characters-missing-in-new-environment.md"
  - kind: "test"
    path: "tests/migrations/test_load_characters_job.py"
  - kind: "test"
    path: "tests/test_load_characters.py"
related_docs:
  - "ADR-0029-character-profile-card-and-content-locale.md"
  - "ADR-0030-call-clip-sets-via-deploy-job.md"
  - "ADR-0032-signed-media-urls-and-access-class-keys.md"
  - "../raw/2026-10-20-characters-missing-in-new-environment.md"
verification: "corroborated"
created_at: "2026-10-20"
updated_at: "2026-11-06"
---
# Context

환경의 콘텐츠는 초기 1회(시드 묶음과 버킷 복사, ADR-0032) 뒤로는 각 환경이 같은 레포 파일로 배포 잡을 돌려 스스로 만든다. 영상·사진 잡은 `file_store.source_ref` 로 멱등이라 환경마다 같은 행이 생긴다. 환경 사이에 객체나 행을 복사하지 않는다.

캐릭터 등록만 이 모델 밖에 있었다. 109·116·126·133·139 가 마이그레이션으로 등록했고, 빈 DB 에서는 건너뛰었다(ADR-0029). 새 환경에는 다음 시드 묶음에 실려 온다는 가정이었다. prod 는 묶음을 다시 뽑기 전에 생겨서 정다온이 빠졌다. 캐릭터가 없으니 그 캐릭터의 영상·사진 잡도 건너뛰었다.

# Decision

- 시드 묶음 뒤에 추가하는 캐릭터는 `data/characters/<handle>.json` 하나로 정의한다. 프로필 칸·음성 묶음(언어별 voice-svc Voice UUID)·단계가 들어간다.
- 배포 잡 `characters`(`scripts.load_characters`)가 `seed` 바로 뒤에 돈다. `character_uid` 나 handle 이 있으면 아무것도 하지 않고, 없으면 시퀀스를 맞춘 뒤 등록한다. 빈 DB 조건이 없다. 시드가 id 를 넣은 뒤라 번호가 겹치지 않는다.
- 미디어 잡(`stage-intro-panels`·`call-clips`·`profile-photos`·`character-media`)이 handle 로 캐릭터를 찾으므로 이 잡은 그 앞이다.
- `character_uid`·`stage_uid` 는 handle 에서 만든 UUID(v5)다. 마이그레이션과 같은 규칙이라 마이그레이션으로 이미 등록된 환경에서 같은 캐릭터로 찾는다. chat-svc 콘텐츠가 환경마다 맞는 것도 이 값 덕분이다.
- 등록 뒤의 정본은 DB 다. 잡은 있는 행을 고치지 않는다. 처음 등록하면 늘 꺼진 채다(`is_active`·`call_enabled`·`chat_enabled`). 켜는 일은 그 환경에서 콘텐츠·음성을 확인한 뒤 따로 한다(`scripts/activate_web_calls.py`).
- 새 캐릭터는 마이그레이션으로 등록하지 않는다. 마이그레이션은 스키마와, 캐릭터를 찾지 않는 데이터 변경만 맡는다.
- 이미 시드 묶음에 있는 캐릭터(109·116·126·133)는 정의 파일을 두지 않는다. 그 마이그레이션의 값은 등록 당시 값이라 지금 정본(DB·프로필 카드)과 다르다. 두 번째 정본을 만들지 않는다. 2026-11-06 기준 파일은 정다온·서도하·백이준·권태윤·윤채이·차유건 여섯이다.
- 정의 파일의 `categories`(선택)는 홈 칩 key 목록이다. 처음 등록할 때만 칩에 넣는다(157 은 그때 있던 캐릭터만 성별로 넣었다).
- 묶음을 다시 뽑아 그 캐릭터가 묶음에 실리면 정의 파일은 지워도 되고 남겨도 된다. 남아 있으면 잡이 건너뛴다.

# Consequences

- 새 환경도, 묶음보다 늦게 생긴 캐릭터도 배포 한 번으로 캐릭터 → 단계 → 미디어 순서로 생긴다.
- 마이그레이션 109~139 는 이력이라 그대로 둔다. 이미 적용된 환경에는 영향이 없다.
- 캐릭터를 이름이나 handle 로 찾는 데이터 마이그레이션은 새 환경에서 그 캐릭터보다 먼저 돈다. 145(`call.video_rate`)는 prod 에 정다온 값을 넣지 않는다. 이런 값은 캐릭터를 찾는 잡이 이 잡 뒤에서 넣어야 한다.
- 프로필 카드·만남 전 이야기의 표시 문구는 `stage-intro-panels` 잡이 묶음 파일로 덮는다. 정의 파일의 소개 문구는 카드가 없을 때만 보인다.

# Verification

- `tests/migrations/test_load_characters_job.py`: head 로 올린 빈 DB 에 시드 묶음을 넣은 뒤(prod 와 같은 순서) 잡이 정다온을 단계 4개·한국어 음성과 함께 꺼진 채로 등록한다. 다시 돌리면 0건이고 운영자가 바꾼 값을 되돌리지 않는다. 139 가 이미 등록한 DB 에서는 0건이다. dry-run 은 쓰지 않는다.
- `tests/test_load_characters.py`: 정의 파일의 uid·단계가 139 와 같고, `characters` 잡이 `seed` 뒤·미디어 잡 앞에 있다.
