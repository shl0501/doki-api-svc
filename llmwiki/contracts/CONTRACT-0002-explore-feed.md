---
schema_version: "llmwiki-1.0"
id: "CONTRACT-0002"
type: "contract"
title: "Explore Feed and Swipe"
description: "Explore tab feed (GET /explore) returning characters with profile video + tags, and swipe recording (POST /explore/{id}/swipe)"
status: "draft"
owners:
  - "TBD"
tags:
  - "contract"
  - "explore"
  - "ios"
applies_to:
  - "app/api/routes/explore.py"
  - "app/api/schemas/explore.py"
  - "app/services/character/explore.py"
  - "app/services/character/profile_tags.py"
  - "app/services/media/thumbs.py"
  - "scripts/build_profile_thumbs.py"
  - "app/api/content_locale.py"
source_refs:
  - kind: "human"
    ref: "사용자 요청 — 탐색 탭에서 프로필(영상·신상·태그)을 가져와 보여주고 iOS(dokilabs-ios-2)에 연결"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-09-character-tags.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-16-web-character-calls.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-21-android-adult-content.md"
related_docs:
  - "../decisions/ADR-0010-media-tagging-and-profile-usage.md"
  - "../decisions/ADR-0011-character-profile-fields.md"
  - "../decisions/ADR-0005-opaque-cursor.md"
  - "../decisions/ADR-0029-character-profile-card-and-content-locale.md"
verification: "corroborated"
created_at: "2026-07-20"
updated_at: "2026-10-21"
review_after: "2027-01-20"
---
# Contract

iOS 탐색(스와이프) 탭이 캐릭터 프로필을 가져와 카드로 재생하는 서버↔클라이언트 계약이다.

## Boundary

- 서버: `GET /api/v1/explore`, `POST /api/v1/explore/{character_id}/swipe`.
- 클라이언트: iOS `dokilabs-ios-2` — `ExploreAPI`(Services) + `SwipeView`(Views).

## Stable Behavior

- `GET /api/v1/explore?limit=&cursor=&locale=` — 인증 불필요(공개).
  - 앱(헤더 없음·`ios`·`android`): **explore_video(`character_media.usage_type`)를 가진, 켠(`is_active`) 캐릭터만** `id` 오름차순으로 반환한다. `character.hidden_ids` 는 뺀다.
  - 웹(`X-Client-Platform: web`): `is_active` 를 보지 않고 `character.hidden_ids` 만 뺀 캐릭터를 `id` 오름차순으로 반환한다(2026-10-10). 등록만 하고 켜지 않은 새 캐릭터와 탐색 영상이 없는 캐릭터도 싣는다. 일부러 내린 캐릭터(유이·정다은)는 마이그레이션 135 가 `hidden_ids` 에 넣어 웹에서도 감춘다. 영상이 없으면 `profile_video_url` 은 null 이고 웹 카드는 사진(없으면 빈 배경)을 그린다. 웹 `call_enabled` 는 `character.call_enabled` 또는 `character.chat_enabled` 이다. 둘 다 꺼진 캐릭터는 "통화 준비 중"을 그린다. 통화 생성 API도 같은 웹 판정을 쓰며, 앱은 기존 `character.call_enabled` 판정을 유지한다. `GET /characters`·`/characters/search` 도 같은 노출 규칙이다(`listed_filter`). 성인 등급·회원 차단 규칙은 그대로다.
  - 안드로이드(`X-Client-Platform: android`): `android.all_characters_enabled`(공개, 처음 값 true)가 켜져 있으면 위 웹 규칙과 같다(목록·검색·탐색·`call_enabled`·통화 생성·챕터 목록). 꺼지면 앱 규칙으로 돌아간다(2026-10-21). 판정은 `availability.client_lists_all_characters`. iOS·헤더 없음은 늘 앱 규칙이다.
  - 성인 캐릭터 카드: `android.adult_content_enabled` 가 켜진 안드로이드와 웹은 성인 캐릭터를 싣고, 이 회원이 못 열면 `locked: true`·`lock_reason`(`identity_verification_required`·`adult_required`·`self_declaration_required`·`region_restricted`)을 싣는다. 안드로이드의 잠긴 카드는 `profile_video_url`·`variants` 가 비고 `profile_photo_url` 도 얼굴 축소본이다. `GET /characters`·`/characters/search` 카드도 같은 두 필드를 싣는다.
  - 각 카드: `id·name·handle·gender·age·job·height·description·hobby·likes·tmi`(ADR-0011 신상 필드) + `profile_video_url`(explore_video CDN URL) + `profile_photo_url`(profile_photo 원본, 없으면 null) + `profile_photo_thumbnail_url`(같은 사진의 카드용 축소본 — 짧은 변 512px JPEG `thumb` 변형, 축소본이 아직 없으면 원본과 같은 값, 사진이 없으면 null. 2026-10-12 추가) + `tags`(최대 4개, `#` 없음).
  - `tags`는 프로필 카드의 언어별 해시태그다. 요청 언어 카드 → 한국어 카드 → 그 영상의 media_tag(ADR-0010) 순으로 처음 비어 있지 않은 것을 준다(ADR-0029).
  - 선택 쿼리 `locale`(`ko`·`en`·`ja`·`hi`, 그 밖은 422). 없으면 로그인 회원의 `content_locale`, 비로그인은 `ko`. 지금은 `tags`만 이 언어를 따르고 이름·소개 같은 신상은 한국어 그대로다.
  - 페이지네이션: `next_cursor`(불투명 커서, ADR-0005). 다음 페이지는 `?cursor=`로 전달.
  - `limit`: 1~50, 기본 20.
- `POST /api/v1/explore/{character_id}/swipe` — 로그인 필요(`Authorization: Bearer`).
  - body `{ "action": "defer" | "reject" }`. 그 외 action은 422.
  - `(member, character)` 조합당 1행(멱등 upsert) — 다시 스와이프하면 `action`만 갱신.
  - 없는 캐릭터는 404. 응답 `{ character_id, action }`.

## Unstable Or Internal Details

- 카드 정렬은 현재 `id` 오름차순(추천 랭킹·개인화 미적용). 향후 태그 기반 랭킹·이미 스와이프한 캐릭터 제외로 바뀔 수 있다.
- `profile_video_url`/`profile_photo_url`은 `storage.public_url`로 합성된 CDN URL(내부 S3 key 구조는 ADR-0007, 노출 안 함).
- 한 캐릭터가 explore_video를 여러 개 가지면 `content_order` 첫 번째만 카드에 쓴다.
- 대표 사진 축소본은 배포 잡 `character-media` 끝의 `scripts.build_profile_thumbs` 가 축소본이 없는 대표 사진만 골라 만든다(멱등, 실패는 경고만). `profile_photo_url` 의 의미(원본)는 바꾸지 않았다 — 앱이 탐색 카드 포스터로 크게 쓰기 때문이다. 목록 아바타(`profile_photo_urls`: 대화·숏츠·캐릭터 목록)는 원래 축소본을 먼저 쓴다.

## Consumers

- iOS `SwipeView`: `GET /explore`를 `.task`에서 로드해 카드로 재생(`RemoteVideoPlayerView`, 음소거 루프). 실패·빈 응답이면 로컬 목업 이미지로 폴백. name·age·job·tags를 오버레이.
- iOS `ExploreAPI.swipe(...)`: 스와이프 기록(베스트에포트).

## Producers

- `app/services/character/explore.py`(`list_explore`·`record_swipe`) → `app/api/routes/explore.py`.

## Change Guidelines

- 카드 필드 추가는 하위호환(옵셔널)로 한다. iOS `ExploreCharacter`는 모르는 필드를 무시하므로 필드 추가는 안전, **제거·이름 변경은 iOS 배포 동기화가 필요**하다.
- `action` enum(`defer`·`reject`) 변경 시 iOS와 동시 배포.
- 정렬·필터를 개인화로 바꿀 때 공개(비인증) 여부를 재검토(개인화는 인증 필요).

## Related Tests

- `tests/routes/test_explore.py` — 피드 필터(앱은 explore_video만, 웹은 hidden_ids 만 뺀 전체)·태그·언어별 카드 태그와 폴백·페이지네이션·스와이프 upsert·auth·404·422.

## Related Documents

- [ADR-0010 Media-level Tagging](../decisions/ADR-0010-media-tagging-and-profile-usage.md)
- [ADR-0011 Character Profile Fields](../decisions/ADR-0011-character-profile-fields.md)
- [ADR-0005 Opaque Cursor](../decisions/ADR-0005-opaque-cursor.md)
- [ADR-0029 Character Profile Card and Content Locale](../decisions/ADR-0029-character-profile-card-and-content-locale.md)
