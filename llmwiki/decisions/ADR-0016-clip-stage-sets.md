---
schema_version: "llmwiki-1.0"
id: "ADR-0016"
type: "decision"
title: "Per-Stage Call Clip Sets"
description: "Add a stage axis to character_clip and character_media so each relationship stage carries its own full set of call clips and its own preview video, separated in S3"
status: "current"
owners:
  - "TBD"
tags:
  - "schema"
  - "call"
  - "relationship"
  - "storage"
  - "migration"
applies_to:
  - "app/models/character/character_clip.py"
  - "app/services/character/clip.py"
  - "app/api/routes/admin.py"
  - "app/api/routes/characters.py"
  - "app/models/character/character_media.py"
  - "app/services/character/media.py"
  - "alembic/versions/023_add_character_clip_stage.py"
  - "alembic/versions/024_add_character_media_stage.py"
source_refs:
  - kind: "human"
    ref: "사용자 요청 — 스테이지가 나뉘면서 한 캐릭터당 통화 영상이 여러 벌이다, 기존 세트를 덮어쓰면 안 되고 DB 확장으로 풀어야 한다 (2026-08-04)"
related_docs:
  - "ADR-0014-character-clip-asset-placement.md"
  - "ADR-0015-relationship-stage-progression.md"
verification: "corroborated"
created_at: "2026-08-04"
updated_at: "2026-08-04"
review_after: "2027-02-04"
---
> 2026-09-08: 저장 구조·내부 식별자 이름은 [ADR-0019](ADR-0019-stage-consolidation.md)가 갱신한다. chapter와 stage는 같은 비즈니스 단계이며 기존 외부 계약과 진행 소유권은 유지한다.

# Context

관계 단계가 오르면 통화 화면의 캐릭터가 통째로 달라진다. 의상도 장소도 바뀐다. 즉 단계 하나가 64편 안팎의 세트 한 벌이고, 캐릭터 한 명이 그 세트를 단계 수만큼 갖는다. ADR-0015가 정한 `member_character.stage`가 "이 사용자가 어느 세트를 볼 자격이 있는가"를 정한다.

`character_clip`에는 그 축이 없었다. 자산을 특정하는 유일 제약이 `(character_id, clip_key, generation)`이라, 2단계 세트의 `bow`를 올리면 1단계 세트의 `bow`가 갱신됐다.

# Problem

두 겹으로 막혀 있었다.

1. **DB** — `clip_key`가 캐릭터 안에서 유일하다는 가정이 곳곳에 박혀 있다. `get_clip`·`delete_clip`이 `clip_key`만으로 조회한다.
2. **S3** — 유일 제약에 `generation`이 이미 있어서 DB 행은 갈 수 있었지만, 키가 `characters/{cid}/calls/{clip_key}/original.mp4`로 `asset_id = clip_key`만 쓴다. 세대를 올려도 **파일은 같은 자리에 덮어써진다.** DB만 고치면 행 두 개가 같은 파일을 가리킨다.

# Decision

## 1. `character_clip.stage` 신설

```
character_clip
  + stage  SMALLINT  NOT NULL  DEFAULT 1     -- 1..3
  UNIQUE (character_id, clip_key, stage, generation)   -- 이름은 그대로
  INDEX (character_id, stage, status)
```

값의 축은 `member_character.stage`와 같다. 다만 `stage=0`(시작 전)에는 통화가 없으므로 클립의 최소값은 1이다. 기존 행은 전부 1로 채운다 — 지금까지 만든 세트가 곧 1단계 세트다.

`generation`을 재사용하지 않는다. 그쪽은 "같은 클립을 다시 뽑아 이전 세대를 retired로 내린다"는 재생성 계보이고, stage는 "동시에 살아 있는 다른 세트"다. 한 컬럼에 겹치면 재생성이 단계를 지운다.

## 2. S3는 단계별 폴더로 가른다

`asset_id_for(clip_key, stage)`가 폴더 이름을 만든다.

> ⚠️ Contradiction: 이 문서가 말하는 폴더 이름 규칙은 2026-10-08 이후 새로 올리는 파일에 적용되지 않는다. [ADR-0032](ADR-0032-signed-media-urls-and-access-class-keys.md)로 객체 키가 무작위 자산 id 가 됐고, 여기 적힌 문자열(`…/calls/[s{단계}__]{clip_key}__{세대}/original.mp4`)은 키가 아니라 적재 도구가 "이미 올렸나"를 판별하는 값(`file_store.source_ref`)으로만 남았다. 판별은 S3 존재 여부가 아니라 그 값을 가진 DB 행이다. `asset_id_for` 는 삭제됐다.

```
stage 1  →  api-svc/characters/6/calls/bow/original.mp4          (기존 경로 그대로)
stage 3  →  api-svc/characters/6/calls/s3__bow/original.mp4
```

(서비스 최상위 접두사 `api-svc/`는 2026-09-07 ADR-0007 개정으로 붙었다 — 이 문서의 요지인 `assetId` 세그먼트 규칙과 무관하다.)

- **1단계는 접두사가 없다.** 단계 축이 생기기 전에 올라간 파일이 전부 그 경로에 있고, 접두사를 붙이면 이미 서비스 중인 파일이 통째로 미아가 된다. S3 객체를 옮기는 마이그레이션을 피한다.
- **구분자는 `/`가 아니라 `__`다.** 키 규약이 `api-svc/characters/{cid}/{category}/{assetId}/{variant}.{ext}`라 `assetId`를 한 칸으로 읽는다(`storage.s3._parse_key`). 슬래시를 넣으면 그 파싱과 `list_assets`·`asset_id_from_key`가 어긋난다.

## 3. 조회는 한 단계만 준다. 없으면 내려간다

`GET /characters/{id}/call-clips?stage=N`이 그 단계의 세트만 반환한다. 한 통화 안에서 세트를 섞으면 클립이 넘어갈 때 옷이 바뀐다.

요청한 단계의 세트가 아직 없으면 **그 아래 단계 중 가진 것 중 가장 높은 것**으로 내려간다(`resolve_stage`). 단계별 세트를 다 만든 캐릭터가 아직 드물어서, 3단계까지 올라간 사용자에게 빈 통화 화면을 주지 않기 위해서다. 올라가지는 않는다 — 아직 못 본 단계의 모습을 미리 보여 주면 안 된다. 실제로 고른 단계를 응답의 `stage`로 돌려준다.

요청 단계는 화면이 고른 값이지만 서버가 그대로 믿지 않는다(2026-10-30). `/call-clips`·`/followup-clip`·`/special-clips`는 요청 단계를 이 회원에게 열린 가장 높은 단계로 먼저 내린다(`stage_access.cap_to_open_stage`). 열린 단계 판정은 캐릭터 상세의 `stages[].unlocked`와 같은 함수(`open_stage_numbers`)다 — 깬 단계 수 + 1까지의 관계 단계, 관계 단계를 다 깨면 특전. 비로그인은 첫 단계만 열려 있다. 거절하지 않고 내린다.

## 4. 단계 미리보기 영상은 `character_media`에 같은 축으로 얹는다

통화 클립뿐 아니라 "이번 단계의 그 사람"을 보여 주는 미리보기 영상도 단계마다 하나씩 필요하다. 새 표를 만들지 않고 기존 프로필 미디어 표에 같은 축을 얹는다.

```
character_media
  + stage  SMALLINT  NULL            -- stage_preview 에만 값이 있다
  + usage_type 'stage_preview'
  INDEX (character_id, usage_type, stage)
```

`character_media`는 이미 자산 1 : 배치 N이라 **같은 media에 배치를 여러 개 달 수 있다.** 영상 한 편을 프로필 영상으로도 단계 미리보기로도 쓸 때 행만 둘이고 S3 파일은 하나다.

```
POST /admin/characters/6/media
  category=profile  usage_type=explore_video,stage_preview  stage=3  file=@preview.mp4

→ character_media  (media 498, explore_video, content_order 1, stage NULL)
                   (media 498, stage_preview,  content_order 0, stage 3)
```

`usage_type`에 쉼표로 여러 슬롯을 주면 파일은 한 번만 올라간다. `stage`는 `STAGE_SCOPED` 슬롯에만 붙고 나머지 행은 NULL로 남는다. 같은 `(character, usage_type, stage)`를 다시 올리면 행이 늘지 않고 그 행이 가리키는 media만 바뀐다 — 단계 미리보기는 한 단계에 한 편이기 때문이다.

노출은 프로필 응답의 `stage_preview_urls`(단계 → URL)다. 클라이언트가 자기 단계로 고른다. `profile_video_url`은 지금처럼 `explore_video`의 `content_order` 첫 행이라 동작이 바뀌지 않는다.

## 5. 쓰기·삭제는 stage를 함께 받는다

| 경로 | stage |
|---|---|
| `POST /admin/characters/{id}/clips` | `stage` form 필드(기본 1) |
| `POST /admin/characters/{id}/clips/{key}/reverse` | `stage` form 필드(기본 1) |
| `DELETE /admin/characters/{id}/clips/{key}` | `stage` 쿼리(기본 1) |
| `GET /admin/characters/{id}/clips` | `stage` 쿼리(생략 시 전 단계) |

기본값 1이라 stage를 모르는 기존 호출자는 동작이 그대로다.

# Decision Rationale

- **컬럼을 더한 이유**: 세트를 가르는 축이 하나뿐이고 값이 1..3으로 닫혀 있다. 전용 표를 두면 통화 조회마다 조인이 하나 는다.
- **1단계에 접두사를 안 붙인 이유**: 이미 live로 나가는 파일 수백 개의 경로를 바꾸는 비용이 접두사의 일관성보다 크다.
- **폴백을 넣은 이유**: stage는 사용자마다 오르는데 세트는 운영이 한 벌씩 만든다. 둘의 속도가 다르므로 빈 응답이 정상 상태로 존재한다.

# Alternatives Considered

- `generation`을 stage로 재사용(`v1`/`v2`/`v3`).
- `clip_key`에 접두사를 넣어(`s3_bow`) 백엔드를 손대지 않기.
- 단계별 세트를 별도 캐릭터 행으로 두기.

# Why Alternatives Are Not Selected Now

`generation` 재사용은 재생성 계보와 세트 축을 한 컬럼에 겹쳐, 클립 한 편을 다시 뽑는 순간 단계 정보가 사라진다. S3 키 분리도 어차피 따로 고쳐야 해서 아낄 수 있는 작업이 없다. `clip_key` 접두사는 서버가 단계를 모르는 채 문자열로만 갈라, 필터링이 클라이언트로 넘어가고 `?stage=`로 거를 수 없다. 별도 캐릭터 행은 프로필·갤러리·팔로우까지 전부 갈라져 같은 인물이 여러 명이 된다.

# Accepted Downsides And Technical Debt

- S3 경로 규칙이 단계마다 다르다(1단계만 접두사 없음). `asset_id_for`를 거치지 않고 키를 직접 조립하는 코드가 생기면 어긋난다.
- 서버가 한 턴의 재생 계획을 세우던 `plan_playback`은 2026-09-29에 지웠다. 단계는 앱이 `GET /characters/{id}/call-clips?stage=`와 `POST /characters/{id}/followup-clip`에 실어 보낸다.
- 단계별 세트를 다 갖춘 캐릭터가 나오기 전까지 폴백이 상시 동작한다. 폴백이 도는지 아닌지는 응답의 `stage`로만 구분된다.

# Must Preserve

- 한 통화는 한 단계의 세트만 튼다. `reaction`·`speaking`·`followup`·`idle`이 서로 다른 단계에서 섞이면 안 된다.
- 폴백은 내려가기만 한다. 요청한 단계보다 높은 세트를 주지 않는다.
- 1단계의 S3 경로에는 접두사를 붙이지 않는다.
- 자산을 특정할 때 `clip_key`만 쓰지 않는다. 항상 `stage`와 함께 쓴다.

# Reconsider When

- 단계가 3개를 넘거나 캐릭터마다 단계 수가 달라질 때.
- 세트를 가르는 축이 단계 말고 더 생길 때(계절·이벤트 의상 등) — 그때는 `character_photo.scenario`처럼 세트를 통째로 묶는 축 하나로 다시 접어야 한다.
- 1단계 S3 객체를 옮길 여유가 생길 때 — 경로 규칙의 예외를 없앨 수 있다.

# Related Code And Documents

- `app/models/character/character_clip.py`(`ClipStage`), `app/services/character/clip.py`(`asset_id_for`·`resolve_stage`)
- `app/api/routes/admin.py`, `app/api/routes/characters.py`
- `app/models/character/character_media.py`(`ProfileUsage.STAGE_PREVIEW`), `app/services/character/media.py`(`attach_usage`), `app/services/character/character_get.py`
- `alembic/versions/023_add_character_clip_stage.py`, `alembic/versions/024_add_character_media_stage.py`
- 생성 파이프라인(별도 저장소 `image-pipeline`): `rpa/publish.py`·`rpa/backend_client.py`의 `stage`, `tools/motion_clip_ops.py --stage`
- [ADR-0014](ADR-0014-character-clip-asset-placement.md), [ADR-0015](ADR-0015-relationship-stage-progression.md)
