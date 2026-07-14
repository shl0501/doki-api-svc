---
schema_version: "llmwiki-1.0"
id: "ADR-0007"
type: "decision"
title: "S3 / CDN Media Key Structure — Character-Scoped, Access-Tiered, Immutable"
description: "Character-scoped, access-tiered S3 key layout with UUID asset folders and immutable keys for media behind CloudFront"
status: "draft"
owners:
  - "TBD"
tags:
  - "decision"
  - "media"
  - "storage"
applies_to:
  - "app/services/storage"
  - "app/models/media"
  - "app/api/routes/admin.py"
source_refs:
  - kind: "human"
    ref: "S3 구조 설계 대화 2026-07-15 — 모든 영상이 캐릭터 종속이라는 전제 확정"
related_docs:
  - "ADR-0003-erd-v2-restructure.md"
  - "ADR-0006-pragmatic-layered.md"
verification: "inferred"
created_at: "2026-07-15"
updated_at: "2026-07-15"
review_after: "2027-01-15"
---
# Context

backend2의 모든 미디어(쇼츠·갤러리·프로필·반응 영상·대화 첨부·통화)는 특정 `character`에 종속된다. 캐릭터에 묶이지 않는 전역 미디어는 현재 도메인에 존재하지 않는다. 저장은 S3, 공개 서빙은 CloudFront(OAC, 버킷 비공개)로 이미 구성돼 있고, 논리 미디어 단위 `media`와 그 변형 `file_store`(원본·썸네일 등)로 스키마가 나뉜다. 크레딧·결제 도메인이 있으므로 일부 미디어는 비공개여야 한다.

# Problem

S3 object key를 어떤 규칙으로 배치할지 정해야 한다. 조회의 진실은 DB(`file_store.key`)에 있으므로 key 구조는 lookup용이 아니라 운영·CDN 캐시·수명주기·접근 권한을 위한 정리다. 캐릭터 종속성과 `media → file_store` 변형 구조를 어떻게 경로에 반영할지, 공개/비공개를 어떻게 가를지, 파일명을 무엇으로 할지를 결정한다.

# Decision Constraints

- 조회 진실은 `file_store.key`(DB)다. S3 경로는 재구성 가능한 보조 정리이지 primary index가 아니다.
- CloudFront가 옛 객체를 최대 24h 캐시하므로 같은 key 덮어쓰기는 stale을 유발한다.
- 크레딧·결제가 있어 비공개 미디어(대화 첨부·유료 산출물)를 공개 미디어와 서빙 정책상 분리할 수 있어야 한다.
- 순차 DB PK를 URL로 노출하면 열거·추정 위험이 있다.

# Decision

S3 key를 다음 규약으로 배치한다.

```
{tier}/characters/{characterId}/{category}/{assetId}/{variant}.{ext}
```

- `tier` — 접근 등급. `public` | `private`. 처음부터 top-level로 분리한다.
- `characters/{characterId}` — 1차 분할. 모든 미디어는 캐릭터 종속이므로 캐릭터가 소유 경로가 된다.
- `category` — 용도. `shorts` | `gallery` | `profile` | `reactions` | `chat` | `calls`.
- `assetId` — 논리 미디어 1건당 UUID hex 폴더. DB `media.id`가 아니라 UUID를 쓴다.
- `variant` — `file_store.variant_type`이 곧 파일명. `original` | `thumb` | `preview` | `hls/…`.

동반 enum 표준:

- `media.media_type`: `image` | `video` | `audio`.
- `character_media.usage_type` / `category`: 위 category 값과 일치시킨다.
- `file_store.variant_type`: 위 variant 값.

불변 key 원칙: 한번 올린 object는 덮어쓰지 않는다. "수정"은 새 `assetId`로 업로드하고 DB 포인터를 교체한 뒤 옛 object를 삭제한다. 따라서 `assetId` 폴더가 사실상 버전 경계이며 CloudFront invalidation이 불필요하다.

예시:

```
public/characters/42/shorts/8f3a…c2/original.mp4
public/characters/42/shorts/8f3a…c2/thumb.jpg
public/characters/42/gallery/1b90…7d/original.jpg
public/characters/42/profile/aa10…e1/avatar.jpg
public/characters/42/reactions/greeting/original.mp4
private/characters/42/chat/room-551/9c22…af/original.jpg
```

# Decision Rationale

- 캐릭터 1차 분할은 "모든 미디어가 캐릭터 종속"이라는 도메인 불변식을 경로가 그대로 표현하고, 캐릭터 단위 용량 집계·일괄 정리·lifecycle rule을 prefix로 걸 수 있게 한다.
- `assetId` 폴더 아래 variant를 형제로 두면 `media`(논리 단위) → `file_store`(변형 N개) 스키마와 1:1로 맞아, 한 미디어의 원본·썸네일·스트리밍본이 한곳에 모인다.
- UUID는 순차 PK 노출·열거를 막고 업로드 순서 의존(먼저 DB insert 후 key 확정)을 없앤다. 현행 `app/services/storage`의 UUID key 생성과도 일관된다.
- `public`/`private`를 처음부터 top-level로 두면 CloudFront behavior·signed URL 정책을 tier prefix 기준으로 나중에 붙일 때 object 이동(재업로드) 없이 전환된다.
- 불변 key는 CDN stale·invalidation 비용을 구조적으로 제거한다.

# Alternatives Considered

- 폴더 id로 DB `media.id`를 사용.
- 접근 등급을 나누지 않고 전부 공개(`public` 단일 tier).
- 캐릭터가 아닌 미디어 타입(`shorts/…`, `gallery/…`)을 1차 분할로.
- 원본 파일명을 key로 사용(현 flat `media/{uuid}.ext` 유지 포함).

# Why Alternatives Are Not Selected Now

- `media.id` 폴더는 순차 ID 노출과 "insert 후 key 확정" 순서 의존을 만든다. 경로 가독성 이점은 DB 조회로 대체 가능해 UUID가 낫다.
- 단일 공개 tier는 크레딧·결제 산출물·대화 첨부가 생길 때 전면 재배치를 강요한다. 지금 tier를 나눠두는 비용이 훨씬 싸다.
- 미디어 타입 1차 분할은 도메인 불변식(캐릭터 종속)을 흐리고 캐릭터 단위 정리를 어렵게 한다.
- 한글 원본 파일명은 macOS의 NFD 정규화로 인코딩·키 불일치(같은 글자, 다른 byte) 문제를 일으킨다(대화에서 실제 관측).

# Evidence

- 스키마: `shorts.character_id`·`gallery.character_id`·`character_media.character_id`·`video_chatting.character_id` 직접 종속, `chatting_media`는 `chatting_room.character_id`로 간접 종속. `media`(논리)–`file_store`(변형) 분리와 `file_store.length`(재생시간) 필드.
- 구성: CloudFront OAC + 버킷 Block Public Access, CDN 도메인 `d2vnjr9ky4ygi1.cloudfront.net`로만 공개 읽기(대화에서 200/403 확인).
- 현행 코드: `app/services/storage/s3.py`의 `build_key`가 UUID hex + prefix로 key를 만들고 `public_url`이 `CDN_BASE_URL` 기준으로 공개 URL을 합성.

# Accepted Downsides And Technical Debt

- 현재 관리자 업로더는 `media/{uuid}.ext`로 flat 저장하며 아직 이 규약(캐릭터·tier·category·assetId)을 따르지 않는다. 업로드 API를 `character_id`·`category`를 받아 규약대로 저장하고 `media`/`character_media`/`file_store`에 연결하도록 확장해야 한다.
- `private` tier의 실제 보호(CloudFront signed URL 발급)는 아직 미구현이다. 규약상 자리만 확보한 상태다.
- 경로만으로는 어떤 `media`인지 알 수 없어(UUID) 운영 시 DB 조회가 필요하다. 의도된 tradeoff다.

# Must Preserve

- `file_store.key`(DB)가 조회의 진실이다. S3 경로 규약을 바꿔도 이 원칙은 유지한다.
- object key는 불변으로 다룬다. 수정은 새 `assetId` + 포인터 교체 + 옛 object 삭제로 처리한다.
- 모든 미디어 경로는 `characters/{characterId}` 아래에 둔다(캐릭터 종속 불변식).
- `tier`는 `public` | `private` 두 값을 유지하고 비공개 미디어를 `public`에 두지 않는다.

# Reconsider When

- 캐릭터에 종속되지 않는 전역/시스템 미디어가 도입될 때(예: 앱 공용 배너).
- 스트리밍(HLS/DASH) 파이프라인이나 이미지 리사이즈 파생이 대량 variant를 만들 때 variant 명명·폴더 규약 확장이 필요할 때.
- 멀티 리전·멀티 버킷이나 저장소 교체가 요구될 때.

# Related Code And Documents

- `app/services/storage/s3.py`, `app/api/routes/admin.py`
- `app/models/media`, `app/models/character/character_media.py`, `app/models/shorts`, `app/models/gallery`
- [ADR-0003 ERD v2 Restructure](ADR-0003-erd-v2-restructure.md)
- [ADR-0006 Pragmatic Layered](ADR-0006-pragmatic-layered.md)

# Open Questions

- `reactions` 카탈로그를 캐릭터별 고정 슬롯(`reactions/greeting/…`)으로 둘지, 자유 `assetId`로 둘지.
- `chat` 미디어의 소유 축을 캐릭터로 볼지, 대화방(`room`) 하위로만 둘지.
