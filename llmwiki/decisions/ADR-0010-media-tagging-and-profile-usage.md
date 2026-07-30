---
schema_version: "llmwiki-1.0"
id: "ADR-0010"
type: "decision"
title: "Media-level Tagging and Profile usage_type Standardization"
description: "Tag profile/shorts/gallery at the shared media row via a normalized tag dictionary, and split profile into explore_video vs profile_photo by usage_type"
status: "draft"
owners:
  - "TBD"
tags:
  - "schema"
  - "media"
  - "tagging"
  - "recommendation"
  - "migration"
applies_to:
  - "app/models/media/tag.py"
  - "app/models/media/media_tag.py"
  - "app/models/character/character_media.py"
  - "app/services/media/tags.py"
  - "app/api/routes/admin.py"
  - "alembic/versions/016_add_media_tags.py"
source_refs:
  - kind: "human"
    ref: "사용자 요청 — profile·shorts·gallery에 키워드를 매핑해 맞춤 추천을 제공하고, 프로필의 탐색용 영상과 단순 사진을 구분"
related_docs:
  - "ADR-0003-erd-v2-restructure.md"
  - "ADR-0007-s3-media-key-structure.md"
verification: "corroborated"
created_at: "2026-07-18"
updated_at: "2026-07-18"
review_after: "2027-01-18"
---
# Context

프로필·쇼츠·갤러리 콘텐츠에 키워드(태그)를 붙여 사용자 맞춤형 추천 알고리즘을 제공하려 한다. 또 프로필이 이제 탐색(스와이프) 화면에서 재생되는 영상과 단순 프로필 사진 두 성격으로 나뉘어, 이를 구분해야 한다.

# Problem

세 콘텐츠 종류(profile·shorts·gallery)에 각 사진·영상마다 여러 태그를 붙이는 저장 구조가 필요하다. 그리고 프로필 슬롯을 "탐색용 영상"과 "기본 사진"으로 구분하는 방법을 정해야 한다.

# Decision Constraints

- profile(`character_media`)·shorts(`shorts`)·gallery(`gallery_media`) 사진·영상은 **모두 `media` 행을 참조**한다.
- 프로필은 여러 개일 수 있고(ADR-0003의 `content_order` 슬롯), 영상 1개로 한정되지 않는다.
- 추천 알고리즘은 "이 태그를 좋아하는 유저 → 같은 태그 콘텐츠" 류의 집계를 단순하게 돌려야 한다.

# Decision

- **media-level 태깅**: 태그를 각 도메인 테이블이 아니라 공유 `media` 행에 붙인다.
  - `tag` — 정규화 태그 사전(`name` UNIQUE, 소문자·trim canonical form, 선택적 `category`).
  - `media_tag` — `media` ↔ `tag` M:N 연결(`UNIQUE(media_id, tag_id)`). profile·shorts·gallery가 한 구조로 커버된다.
- **프로필 슬롯 구분**: `character_media.usage_type` 값을 표준화한다.
  - `explore_video` — 탐색(스와이프)용 프로필 영상(`media_type='video'`).
  - `profile_photo` — 기본 프로필 사진(`media_type='image'`).
  - 새 컬럼/테이블 없이 기존 `usage_type`(String) 값 규약으로 처리하고 `media_type`과 교차 검증한다.
- **admin 업로드/조회 배선**: `POST .../media`(category=`profile`)는 `usage_type`(미지정 시 media 종류로 유추)과 `tags`(쉼표 구분)를 받는다. `GET .../media?category=profile`은 `usage_type`과 `tags`를 함께 응답한다.

# Decision Rationale

- 세 콘텐츠가 모두 `media`로 수렴하므로, `media`에 태깅하면 조인 하나로 추천이 끝나고 도메인별 로직 중복이 사라진다.
- 정규화 사전(`tag`)은 같은 키워드를 한 행으로 재사용해 오타·중복을 막고 유저↔태그 집계를 단순화한다.
- 프로필 구분은 성격 차이만 표현하면 되므로 기존 `usage_type` 값 규약으로 충분하다. 새 컬럼은 마이그레이션·검증 비용만 늘린다.

# Alternatives Considered

- 도메인별 태그 테이블 3개(`profile_media_tag`·`shorts_tag`·`gallery_media_tag`)를 `character_video_trigger` 패턴대로 신설.
- 태그를 비정규화 문자열 컬럼으로 각 미디어에 직접 저장.
- 프로필 구분을 위한 전용 컬럼(`profile_kind` ENUM) 추가.

# Why Alternatives Are Not Selected Now

도메인별 태그 테이블은 추천 쿼리를 3번 중복시키고 신규 테이블을 3개 늘린다. 비정규화 문자열은 "이 태그 좋아하는 유저" 집계에서 오타·중복으로 정확도가 떨어진다. 프로필 전용 컬럼은 `usage_type`이 이미 슬롯 구분 역할을 하므로 중복이다.

# Evidence

- 마이그레이션 `016_add_media_tags`가 `tag`·`media_tag`를 신설한다(테스트 체인 base→016 선형 확인).
- `tests/routes/test_admin.py`: 이미지 프로필→`profile_photo`, 영상 프로필→`explore_video` 유추, `usage_type`↔media 종류 불일치 400, 태그 정규화(소문자·중복 제거) 왕복을 검증한다(138 passed).

# Accepted Downsides And Technical Debt

- shorts·gallery는 아직 admin 업로드가 S3 저장만 하고 DB 카탈로그로 기록되지 않아(ADR-0007 참고), 태그 배선은 profile 경로에만 연결됐다. `media`-level 스키마·`app/services/media/tags.py`는 범용이라 shorts·gallery 배선은 후속 작업이다.
- 카탈로그 영상(`character_video`)은 재생 매칭용 `character_video_trigger`를 별도로 가지며, 추천 `media_tag`와는 목적이 달라 통합하지 않았다.

# Must Preserve

- profile 업로드 시 `explore_video`↔`video`, `profile_photo`↔`image` 일치 검증을 유지한다.
- `media_tag`의 `UNIQUE(media_id, tag_id)`, `tag.name` UNIQUE(정규화 canonical form)를 유지한다.
- profile 삭제 시 `media_tag` 행도 함께 제거한다(sqlite 테스트는 FK CASCADE 미보장이라 서비스에서 명시 삭제).

# Reconsider When

- shorts·gallery가 DB 카탈로그로 정식 편입되어 태그 배선이 필요할 때.
- 추천이 태그 가중치(weight/score)나 출처(manual/ai) 구분을 요구할 때(현재 `media_tag`는 연결만 저장).

# Related Code And Documents

- `app/models/media/tag.py`, `app/models/media/media_tag.py`, `app/services/media/tags.py`
- `app/models/character/character_media.py`(`ProfileUsage`), `app/api/routes/admin.py`
- `alembic/versions/016_add_media_tags.py`
- [ADR-0003 ERD v2](ADR-0003-erd-v2-restructure.md), [ADR-0007 S3 Media Key](ADR-0007-s3-media-key-structure.md)

# Open Questions

- ADR-0003은 프로필 `usage_type`을 `'avatar'|'banner'|'profile_video'`로 재사용한다고 기술했으나, 실제 코드는 그간 단일 `'profile'` 값만 저장해 왔다. 본 ADR이 `explore_video`|`profile_photo`로 값을 확정하므로 ADR-0003의 해당 서술과 어긋난다 — ADR-0003의 "프로필 고정 슬롯" 문장을 후속 정정할지 확인 필요.
