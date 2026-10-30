---
schema_version: "llmwiki-1.0"
id: "ADR-0014"
type: "decision"
title: "Character Clip — Asset and Placement Split"
description: "Store character videos as character_clip assets with character_clip_slot placements so one file can serve several playback roles, keyed by the generation pipeline's clip_key"
status: "draft"
owners:
  - "TBD"
tags:
  - "schema"
  - "video"
  - "call"
  - "migration"
  - "pipeline"
applies_to:
  - "app/models/character/character_clip.py"
  - "app/models/character/character_clip_slot.py"
  - "app/models/character/character_clip_trigger.py"
  - "app/services/character/clip.py"
  - "app/services/storage/s3.py"
  - "app/api/routes/admin.py"
  - "app/api/routes/characters.py"
  - "alembic/versions/021_add_character_clip.py"
source_refs:
  - kind: "human"
    ref: "사용자 요청 — 생성 파이프라인이 만든 통화 영상을 S3와 DB에 함께 저장하고, 어떤 영상인지·언제 쓰는지 백엔드가 정확히 알게 한다"
related_docs:
  - "ADR-0007-s3-media-key-structure.md"
  - "ADR-0012-call-video-play-type.md"
  - "ADR-0013-character-signature-actions.md"
  - "../raw/2026-09-23-special-clip-content-flags.md"
  - "../raw/2026-09-25-special-clip-live-audit.md"
  - "../raw/2026-09-25-special-clip-purchase-access.md"
verification: "corroborated"
created_at: "2026-07-27"
updated_at: "2026-09-25"
review_after: "2027-01-27"
---
# Context

캐릭터 통화 영상을 외부 생성 파이프라인(`image-pipeline`)이 카탈로그 단위로 만든다. 카탈로그의 클립마다 고유 id(`bow`·`cheek_poke` 같은 `clip_key`)와 생성 맥락(motion prompt·참조 사진·분류·QC 점수)이 있고, 한 캐릭터당 수십 편이 한 번에 만들어진다. 이 결과물이 S3와 DB에 함께 들어가야 통화 화면이 쓸 수 있다.

# Problem

기존 `character_video`(ADR-0012)와 `character_action`(ADR-0013)은 파이프라인 결과물을 담기에 세 가지가 부족하다. 어떤 클립인지 식별할 컬럼이 없고, 어떻게 만들었는지 남길 자리가 없으며, 같은 영상을 두 가지 재생 역할로 쓰려면 파일부터 다시 올려야 한다.

# Decision Constraints

- 생성 결과물과 DB 행을 잇는 안정적인 식별자가 필요하다. 재생성이 반복되므로 uuid로는 안 된다.
- 같은 영상이 말하기 뒤 연출(followup)이면서 유저 버튼(action)일 수 있다. 실제로 라이브 DB에서 같은 파일이 `calls`와 `actions`로 각각 업로드돼 `file_store` 27행이 실제 파일 11개였다.
- 파일 저장은 기존 `media`/`file_store`와 S3 key 규약을 재사용한다(ADR-0007).
- 재생 규칙(무드 판정·연출 선택)은 아직 확정 전이므로, 나중에 통째로 재분류할 수 있어야 한다.

# Decision

- **자산과 배치를 분리한다.** `character_clip`이 "이 영상이 무엇인가", `character_clip_slot`이 "언제 재생하는가"를 담고 자산 1 : 배치 N이다. 파일은 자산당 하나다.
- **`clip_key`가 식별자다.** 생성 카탈로그의 clip id를 그대로 쓰고 `(character_id, clip_key, generation)`에 unique를 건다. 같은 클립을 다시 올리면 행과 파일이 늘지 않고 갱신된다.
- **S3 key의 asset 폴더도 `clip_key`다.** `storage.upload()`에 `asset_id` 인자를 추가해 `api-svc/characters/{cid}/calls/bow/original.mp4`로 저장한다(서비스 접두사는 ADR-0007, 2026-09-07). 경로만 봐도 무슨 영상인지 알고, 재생성은 같은 키를 덮어쓴다.
- **생성 계보는 `meta`(JSONB)에 통째로 담는다.** motion prompt·참조 사진·category·group·tier·valence·모델·QC 점수 등이다. 재생에 쓰지 않으므로 정규 컬럼으로 쪼개지 않는다.
- **`play_type`은 5종이다**: `idle`·`speaking`·`reaction`(말하기 전)·`followup`(말하기 후)·`action`(유저 버튼). `followup`이 신설이고, `action`은 ADR-0013의 버튼 발동을 슬롯으로 흡수한 것이다.
- **무드는 `good`·`bad` 2분법이다.** 생성 파이프라인이 클립마다 시작 사진을 미소(good)와 무표정(bad)으로 가르고 영상이 그 표정으로 되돌아오므로, 무드 축이 곧 시작 사진 축이다. 무드 미지정 클립은 idle 풀에서 `good`으로 묶는다.
- **수명 주기는 `status`가 갖는다**: `draft`(생성됨)·`live`(검수 통과, 노출)·`retired`(대체됨). 통화 조회는 `live`이면서 슬롯이 활성인 것만 반환한다.
- **특별행동 분류·표시 메타데이터를 자산에 둔다**: `character_clip`과 아직 공존하는 레거시 `character_action`의 `action_category`(`aegyo|touch|sexy|private`, 분류 전은 `NULL`)·`access_tier`(`free|paid`)·`audience_rating`(`ALL|ADULT`)을 영상별 검수·표시에 쓴다. 기존 영상은 `NULL`·`free`·`ALL`로 보존하고, 클립 재업로드에서 값을 생략하면 기존 분류를 덮어쓰지 않는다.
- **API**: admin은 `POST/GET/DELETE /api/v1/admin/characters/{id}/clips`, 공개 조회는 `GET /api/v1/characters/{id}/call-clips`(재생 역할별 그룹, idle은 무드 풀)와 `GET /api/v1/characters/{id}/special-clips`를 제공한다. 특별행동 응답은 DB 정본 `action_category`와 구 클라이언트 호환 `category`, `access_tier`, `audience_rating`, `clip_key`를 반환하며 stage가 없는 레거시 `character_action`도 모든 stage의 목록에 합친다. 유료·성인 영상과 private 탭 영상은 `/call-clips` 자동 후보에서 제외하고 `/special-clips`가 잠금 상태와 URL 가시성을 결정한다. 여자친구 조건은 `/special-clips`에만 걸린다.
- **기존 `character_video`·`character_action` 구조는 유지한다.** 다만 레거시 특별행동도 같은 분류를 저장해야 하므로 `character_action`에는 세 메타데이터 컬럼만 추가한다. 신규 경로를 나란히 두고, 라이브 데이터 이관과 구 테이블 제거는 후속으로 미룬다.
- **초기 운영 분류**: `touch`와 `aegyo`는 별도로 유지하지만, 이번 검수의 기존 `touch` 28편은 모두 `aegyo`로 재분류됐다. 094 배포 후 전 캐릭터 공개 API를 점검해 클라이언트 폴백에만 의존하던 이서연 레거시 12편도 095에서 `aegyo`로 확정했다. 최종 132편은 `aegyo=90`·`sexy=40`·`private=2`·`touch=0`이다. 박세라 `다리 벌려 앉기`·`끈 내리기`가 `private`이며 이 둘만 `paid`·`ADULT`다. 그 밖의 특별행동은 `free`로 시작한다.

# Decision Rationale

- 자산과 배치를 나누면 같은 파일을 여러 역할에 배치해도 S3 객체와 `media` 행이 하나로 유지된다. 지금 관측된 중복(파일 1개가 9행)이 구조적으로 불가능해진다.
- `clip_key`가 있으면 재생 규칙이 나중에 바뀌어도 `UPDATE ... WHERE clip_key IN (...)`으로 일괄 재분류할 수 있다. 재생 규칙 확정을 자산 적재보다 뒤로 미룰 수 있게 하는 것이 이 컬럼의 목적이다.
- `meta`를 JSONB로 두면 파이프라인이 아는 정보를 잃지 않으면서 컬럼이 난립하지 않는다. 실제로 조회 조건이 되는 필드가 생기면 그때 정규 컬럼으로 승격한다.
- `status`가 있으면 생성 직후 결과물을 DB에 넣어두고 검수 후 노출할 수 있다. 파이프라인은 QC 이전에도 적재를 끝낼 수 있다.

# Alternatives Considered

- `character_video`에 `clip_key`·`meta`를 추가하고 `character_action`이 `character_video`를 참조하도록 확장.
- 쓰이지 않는 `character_video.intent` 컬럼을 clip id 저장에 재활용.
- 생성 메타를 정규 컬럼(category·group·tier·valence)으로 각각 신설.

# Why Alternatives Are Not Selected Now

`character_video` 확장은 자산과 배치를 계속 한 테이블이 겸하게 해서, 한 클립을 reaction과 followup 양쪽에 배치하는 것이 여전히 불가능하다. `intent` 재활용은 컬럼 이름과 의미가 어긋나 나중에 읽는 사람을 오도한다. 생성 메타의 정규 컬럼화는 재생에 쓰이지 않는 축까지 스키마에 고정시켜, 카탈로그 분류 체계가 바뀔 때마다 마이그레이션을 부른다.

# Evidence

- 마이그레이션 `021_character_clip`이 세 테이블을 생성한다(라이브 적용 확인, `alembic_version=021_character_clip`).
- `tests/routes/test_clips.py` — S3 key에 clip_key 포함·메타 보존·슬롯 다중 배치 시 media 1행·같은 clip_key 재등록 시 갱신·generation 분리 보존·`live`만 공개·검증 규칙·404 (159 passed).
- 중복 근거: 변경 전 라이브 DB에서 `file_store`를 `size_byte`로 묶으면 한 파일이 `calls`·`actions`에 걸쳐 9행·5행·4행·2행으로 존재했다.

# Accepted Downsides And Technical Debt

- `character_video`·`character_action`과 신규 구조가 당분간 공존한다. `/call-videos`와 `/call-clips`가 서로 다른 테이블을 본다.
- 라이브 데이터 이관(구 25행)과 구 테이블 제거가 미완이다.
- `status` 전이는 API로 직접 바꾸는 수단이 아직 없다(업로드 시 지정만 가능).
- 특별행동 가격은 현재 모든 영상에 공통인 `app_config.price.call_action_cost` 한 값이다. 영상별 가격·묶음 할인은 지원하지 않는다.
- `mood`가 2종이라 구 `character_video.emotion`의 3종(`happy`·`neutral`·`bad`)과 값 어휘가 다르다. 라이브 데이터 이관 시 `happy`→`good` 매핑이 필요하다.

# Must Preserve

- `clip_key`는 S3 폴더 이름이 되므로 소문자·숫자·밑줄·하이픈만 허용한다.
- `(character_id, clip_key, generation)`은 unique다. 재등록은 갱신이지 신규 행이 아니다.
- 통화 조회는 `status='live'` + 슬롯 `is_active`만 노출한다.
- `action` 슬롯은 `label`(버튼 이름)이 필수다.
- `mood`는 `good`·`bad` 2종이다. 미지정은 idle 풀에서 `good`으로 취급한다.

# Reconsider When

- 라이브 데이터를 신규 구조로 이관하고 `character_video`·`character_action`을 제거할 때.
- `meta`의 특정 필드가 조회 조건이 될 때 → 정규 컬럼으로 승격.
- 서버가 무드 판정·연출 선택을 맡게 될 때 → 재생 규칙을 슬롯에 표현할지 재검토.

# Related Code And Documents

- `app/models/character/character_clip.py`(`ClipPlayType`·`ClipMood`·`ClipStatus`), `character_clip_slot.py`, `character_clip_trigger.py`
- `app/services/character/clip.py`(`register_clip`·`call_clips`), `app/services/storage/s3.py`(`upload(asset_id=...)`)
- `app/api/routes/admin.py`(clips CRUD), `app/api/routes/characters.py`(`/call-clips`), `app/api/schemas/clip.py`
- [ADR-0007 S3 Media Key](ADR-0007-s3-media-key-structure.md), [ADR-0012 Call Video play_type](ADR-0012-call-video-play-type.md), [ADR-0013 Signature Actions](ADR-0013-character-signature-actions.md)

# Open Questions

- 라이브 데이터 이관 시점과 구 테이블 제거 시점.
- `neutral` 무드를 생성 단계에서 만들지, 조회 시 `happy` 폴백으로 처리할지.
