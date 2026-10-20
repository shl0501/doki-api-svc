---
schema_version: "llmwiki-1.0"
id: "ADR-0029"
type: "decision"
title: "Character Profile Card and Content Locale for Authored Content"
description: "Keep per-locale profile cards, staged TMI, localized panels and Korean fallback, while resolving profile and explore language from explicit queries or the unified preferred-locale account selection"
status: "draft"
owners:
  - "TBD"
tags:
  - "character"
  - "profile"
  - "locale"
  - "stage"
applies_to:
  - "app/models/character/character_profile_card.py"
  - "app/models/character/character_stage_intro_panel.py"
  - "app/services/character/character_get.py"
  - "app/api/routes/characters.py"
  - "app/api/schemas/character.py"
  - "alembic/versions/107_stage_intro_panel_locale.py"
  - "alembic/versions/108_character_profile_card.py"
  - "alembic/versions/109_register_yoon_chaerin.py"
  - "alembic/versions/125_content_locale_hi.py"
  - "alembic/versions/134_profile_card_tags.py"
  - "app/api/content_locale.py"
  - "app/api/routes/explore.py"
  - "app/services/character/explore.py"
  - "app/services/character/profile_fields.py"
  - "app/api/routes/shorts.py"
  - "app/api/routes/gallery.py"
  - "app/services/content_localization.py"
  - "app/services/character/profile_tags.py"
  - "scripts/load_stage_intro_panels.py"
  - "data/character_profile_cards.json"
  - "data/approved_stage_stories.json"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-10-15-android-qa-feed-localization.md"
  - kind: "test"
    path: "tests/routes/test_shorts_api.py"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-13-unified-account-locale-prd-lld.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-09-character-tags.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-07-hindi-locale.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-04-profile-card-and-content-locale.md"
  - kind: "test"
    path: "tests/test_character_profile_card.py"
  - kind: "test"
    path: "tests/migrations/test_profile_card_and_chaerin_migration.py"
  - kind: "test"
    path: "tests/migrations/test_member_content_locale_hi_migration.py"
  - kind: "test"
    path: "tests/test_hindi_authored_content.py"
  - kind: "test"
    path: "tests/routes/test_explore.py"
  - kind: "test"
    path: "tests/migrations/test_profile_card_tags_migration.py"
related_docs:
  - "ADR-0011-character-profile-fields.md"
  - "ADR-0023-account-content-locale.md"
  - "ADR-0028-interactive-stage-story.md"
  - "../raw/2026-10-04-profile-card-and-content-locale.md"
verification: "corroborated"
created_at: "2026-10-04"
updated_at: "2026-10-20"
---

## 2026-10-20 QA Update

해외 언어 QA에서 단계 카드의 `label`·`story`, 게시물·숏츠의 `caption`이 한국어 정본으로 노출되는 문제가 확인되었다. 단계 `label`은 기존 단계명 네 가지의 언어별 문구를 사용하고 `story`는 배포 묶음 `data/approved_stage_stories.json`에 이미 저작된 언어별 `intro_story`를 조회한다. 구형 `intro` 장과 번역 벌이 없는 `intro_panels`는 한국어로 폴백하지 않고 빈 목록을 준다. 번역되지 않은 `story`도 `null`이다. 한국어 요청의 기존 값은 유지한다.

숏츠와 갤러리의 공통 캡션은 출하된 한국어 문구에 대해 `app/services/content_localization.py`의 `ko | en | ja | hi | es` 문구를 응답 시 선택한다. 새 한국어 캡션에 번역이 아직 없으면 해외 언어 응답에서 `null`을 준다. `GET /api/v1/characters/{id}/gallery`에도 선택 `locale` 쿼리를 추가하고, 기존 계정 언어 해석을 기본값으로 쓴다. 이는 아래에 기록된 과거 한국어 폴백·캡션 유지 방침을 해당 필드에 한해 대체한다. 프로필 카드 칸별 폴백은 계속 유지한다.

## 2026-10-13 Supersession

사용자가 승인한 `2026-10-13-prd.md`와 `2026-10-13-lld.md`가 독립 계정 언어 입력과 2026-10-12 두 컬럼 영구 유지 계획을 대체한다. 원문은 `/Users/johnhuh619/Documents/Codex/2026-10-12/new-chat/outputs/unified-account-locale/`에 있으며 [새 결정 근거](../raw/2026-10-13-unified-account-locale-prd-lld.md)와 [ADR-0023](ADR-0023-account-content-locale.md)을 따른다.

이 ADR의 저작 콘텐츠 언어별 행·TMI·패널 한 벌·한국어 번역 폴백·캐릭터 등록은 유지한다. 화면 언어와 독립인 계정 콘텐츠 축이라는 설명만 단일 preferred locale 계정 선택에서 도출하는 규칙으로 대체한다.

Stage A는 같은 행의 두 컬럼을 임시로 해석하고 함께 저장한다. 최종 B/C는 preferred-only 런타임과 별도 컬럼 삭제다. 별도 A·B 릴리스와 C contract migration을 로컬로 준비했고 운영 배포·C 컬럼 삭제·실제 Hindi 제공은 완료로 기록하지 않는다. 과거 Context와 migration 설명은 당시의 이력이다. 현재 전환·복구 gate는 [runbook](../../docs/runbooks/unified-account-locale.md)을 따른다.

# Context

사용자는 윤채린을 등록하고, 기존 다섯 명과 윤채린에 만남 전 이야기를 적용하고, 캐릭터마다 TMI 같은 신상을 넣어 프로필 카드에 보이게 하라고 했다. 이어서 이 화면들이 DB·백엔드만 고쳐도 바뀌어야 하고 영어·일본어도 실을 수 있어야 한다고 했다. 지금까지 캐릭터 신상과 패널은 한국어 한 벌뿐이었다.

# Decision

## Content Locale Axis

저작 콘텐츠의 언어는 명시 query가 없으면 ADR-0023의 단일 계정 선택 `preferred_locale`에서 도출한 `ko | en | ja | hi`를 따른다. A는 legacy 두 컬럼을 해석하고 B/C는 preferred locale만 읽는다. 화면과 콘텐츠를 독립 설정으로 취급하지 않는다. `125_content_locale_hi`부터 프로필 카드와 인트로 패널의 CHECK도 `hi`를 허용한다. 번역 누락 시 기존 한국어 폴백은 유지하며, 힌디어 행이 남아 있으면 125 downgrade를 거절한다. 회원 컬럼 삭제는 저작 콘텐츠의 locale 컬럼을 제거하지 않는다.

- `GET /api/v1/characters/{id}`는 선택 쿼리 `locale`을 우선한다. 없으면 로그인 회원의 공통 계정 언어에서 도출한 콘텐츠 코드를 사용하고 비로그인은 `ko`를 사용한다. 허용값 밖은 422다. query는 해당 조회만 바꾸며 계정 값을 저장하지 않는다. 응답의 `content_locale`은 선택한 언어 축이며, 번역이 없는 칸이나 단계는 이 값이 `hi`여도 한국어로 내려갈 수 있다.
- `character_stage_intro_panel.locale` 을 더하고 유일성 키를 `(character_stage_id, locale, panel_no)` 로 바꾼다. 단계마다 한 벌만 준다. 요청한 언어의 벌이 있으면 그것을, 없으면 한국어 벌을 준다. 두 언어의 패널을 섞지 않는다.
- 번역은 묶음 파일에 같은 모양의 항목을 `"locale": "en"` 처럼 더해 싣는다. 번역이 없는 동안 모든 언어가 한국어 내용을 받는다.

## Profile Card Table

`character_profile_card` 는 캐릭터와 언어마다 한 줄이다.

- 새 항목: `mbti`, `favorite_foods`, `favorite_drink`, `dislikes`, `ideal_date`, `everyday_habit`, `tmi_items`.
- 기존 항목의 번역: `name`, `tagline`, `description`, `job`, `hobby`, `likes`, `tmi`. 한국어 줄에서는 비워 두고 정본은 계속 `character` 다.
- 응답은 칸마다 요청한 언어 → 한국어 카드 → `character` 컬럼 순으로 고른다.

`tmi_items` 는 `[{"text", "reveal_stage"}]` 다. 회원의 관계 단계가 `reveal_stage` 에 못 미치면 그 줄은 `locked: true` 이고 `text` 가 없다. 문장은 열린 뒤에만 내려간다. 기존 `tmi` 한 줄은 구버전 앱을 위해 그대로 내려간다.

## Authored Hindi Content Readiness

현재 프로필 카드와 인트로의 정본은 이 저장소의 `data/character_profile_cards.json`과 `data/approved_stage_stories.json`이다. `deploy/roles.yaml`의 `stage-intro-panels` 잡이 migration과 seed 뒤에 두 묶음을 적재한다. 별도의 백오피스 저작 원장이나 promotion을 정본으로 삼는 경로는 아직 없고, DB 정본 전환은 `docs/tech-debt.md` S1의 미착수 작업이다. 다른 콘텐츠의 `data/seed/content.json` export·load 경로와 구분한다.

2026-10-07 후속 사용자 요청으로 두 정본에 힌디어 카드 7개와 인트로 21세트, 패널 243개를 추가했다. 전체 묶음은 한국어·힌디어 각각 같은 캐릭터 7명과 관계 단계 3개를 포함한다. 한국어 항목의 원문 바이트와 값은 최신 main 그대로 보존했다. 힌디어 이름·신상·취향·TMI와 패널 본문·표지·선택지·응답·도착 문구는 데바나가리로 작성하며 한국 배경, 여성 화자의 어미와 관계 단계별 대우를 따른다. `yoon-chaerin`의 현재 표시 이름은 migration 112의 남규리이므로 힌디어 이름도 `नाम ग्युरी`로 싣고 handle은 보존한다.

- 프로필 카드는 같은 `character_handle`에 `locale: hi`를 지정한 항목을 더한다. 이름·소개·직업 등의 기존 신상 번역과 취향·TMI 문장을 `CARD_FIELDS`에 맞게 싣는다. `(character_id, locale)`은 유일해야 하고 필드별 길이 제약을 지킨다. `tmi_items`의 각 항목은 비어 있지 않은 `text`와 정수 `reveal_stage` 0~3을 갖는다. 빠진 필드는 한국어 카드와 기존 `character` 컬럼으로 폴백한다.
- 인트로는 같은 `character_handle`, `stage_no`에 `locale: hi`를 지정한 패널 한 벌을 더한다. 본문·선택지·응답·도착 버튼과 `presentation`의 문구를 함께 번역한다. 패널 번호는 1부터 연속이어야 하며 `(character_stage_id, locale, panel_no)`은 유일하다. 선택지는 서로 다른 id의 2~4개 항목을 갖고, 마지막 패널은 `ARRIVAL`이며 `action_text`가 필요하다. 사진은 기존 HTTPS 자산을 재사용할 수 있고, `photos_pending`이 아니면 서로 다른 PHOTO 세 장이 필요하다. 번역 벌이 없는 단계는 한국어 벌 전체를 사용한다.
- 적용 순서는 migration 125 다음에 검수된 묶음 적재다. 이번 작업에서는 서비스 DB 입력, 자산 업로드, 운영 배포를 실행하지 않는다. Voice 언어 매핑의 409 정책은 프로필·패널의 한국어 폴백과 별도로 유지한다.

새 힌디어 항목은 같은 handle·단계·패널 순서·선택지 id·응답 타입·미디어·연출 설정을 재사용한다. 새 캐릭터나 단계 UID를 발급하지 않으며 사진 대기 상태인 남규리와 강하린의 사진 부재도 보존한다. 기존 로더의 반복 적재와 `GET /api/v1/characters/{id}?locale=hi`를 함께 검증해 일곱 프로필의 번역 가능한 신상과 21단계 패널에서 한국어 폴백을 사용하지 않음을 확인한다.

기존 응답의 `stages[].story`와 `stages[].label`은 언어 컬럼이 없는 `character_stage.intro_story`·`display_name`을 읽는다. 로더는 `intro_story`를 한국어 항목에서만 갱신하므로 이 두 legacy 필드는 한국어를 유지한다. 힌디어 만남 전 본문은 `intro_panels`에 실리며, JSON의 힌디어 `intro_story`도 저작하지만 legacy 컬럼에 덮어쓰지 않는다. 성별 enum과 기존 식별자도 번역하지 않는다.

## Character Hashtags

2026-10-09 사용자 요청으로 캐릭터 해시태그를 DB로 옮겼다. 앱·웹은 `tags`를 `#칩`으로 그리고, 비어 있으면 한국어 `hobby` 문장에서 낱말을 뽑아 대신 쓴다. 탐색의 `tags`는 탐색 영상의 media_tag였는데 실제로는 늘 비어 있었다.

- `134_profile_card_tags`가 `character_profile_card.tags`(JSONB, nullable)를 더한다. CHECK `ck_character_profile_card_tags`는 배열, 최대 4개, 각 항목은 `#` 없는 1~12자 문자열이고 공백만인 낱말을 막는다. 되돌리면 컬럼과 CHECK만 지워진다.
- 묶음 로더가 같은 규칙과 중복 낱말을 먼저 검사한다(`app/services/character/profile_tags.py`의 `tag_problem`). 정본은 `data/character_profile_cards.json`의 카드별 `tags`이며 검토용 표는 `docs/content/2026-10-09-character-tags-draft.md`다.
- `GET /api/v1/characters/{id}`의 `tags`는 다른 카드 칸처럼 요청 언어 카드 → 한국어 카드 순이다. 둘 다 없으면 빈 목록이다.
- `GET /api/v1/explore`는 선택 쿼리 `locale`을 받는다. 언어는 프로필과 같은 순서(`locale` → 공통 계정 선택에서 도출한 콘텐츠 코드 → `ko`, `app/api/content_locale.py`)로 고르고 계정에 저장하지 않는다. `tags`는 요청 언어 카드 → 한국어 카드 → 탐색 영상 media_tag 순이다. 2026-10-15 Android QA 보완으로 탐색의 이름·직업·소개·취미·좋아하는 것·기존 공개 TMI도 요청 언어 카드 → 한국어 카드 → `character` 정본 순으로 칸마다 선택한다. `localized_profile_fields`가 목록 전체를 한 번에 조회하므로 캐릭터별 추가 쿼리를 만들지 않는다. 단계별 `tmi_items`는 탐색에 추가하지 않는다.
- `GET /api/v1/shorts`도 선택 쿼리 `locale`과 같은 계정 언어 해석을 사용하며 `character_name`을 같은 카드 번역으로 선택한다. 쿼리는 계정 언어를 저장하지 않고, 미디어·노출 등급·잠금·구매 인가·커서 순서는 바꾸지 않는다. 캡션·음원명은 별도 번역 정본이 없으므로 기존 저작값을 유지한다.
- `GET /api/v1/characters`, `/characters/search`, `/members/me/following`, `/conversations`, `/members/me/likes/shorts`, `/members/me/blocks`도 선택 쿼리 → 계정 언어 → 한국어 순서로 이름을 고른다. 목록의 소개도 카드 번역을 사용하고, 검색은 선택 언어 카드의 이름·소개를 찾는다. MY 화면은 팔로우·대화·좋아요 응답을 그대로 쓰므로 같은 캐릭터의 이름이 화면마다 달라지지 않게 한다. 번역이 없으면 한국어 카드와 기존 정본으로 내려간다.

## Yoon Chaerin Registration

109가 윤채린(`yoon-chaerin`)과 관계 단계 세 개를 넣는다. 사진·영상·음성·chat-svc 콘텐츠가 없으므로 `is_active`·`call_enabled`·`chat_enabled` 가 모두 꺼진 채다. 목록·탐색·쇼츠에 나오지 않는다. id 를 직접 넣은 프로필 조회는 열린다(내린 캐릭터의 기존 동작이며 유이·정다은도 같다). 통화할 단계가 없으므로 만남 전 이야기는 응답에 실리지 않는다.

`character_uid` 와 `stage_uid` 는 이름에서 만든 UUID(v5)를 마이그레이션에 적는다. 환경마다 값이 달라지면 chat-svc 콘텐츠가 한 환경에서만 맞기 때문이다. 캐릭터 id 와 단계 id 는 그 DB 의 다음 번호다.

빈 DB 에서는 등록하지 않는다. 새 환경은 이 뒤에 시드가 id 를 직접 넣으므로, 먼저 번호를 받으면 시드 행과 겹쳐 시드가 그 행을 건너뛴다. 새 환경에는 다음 시드 묶음에 실려 온다.

2026-10-20 부터 새 캐릭터는 마이그레이션이 아니라 [ADR-0033](ADR-0033-character-registration-via-deploy-job.md)의 정의 파일과 `characters` 배포 잡으로 등록한다. "다음 시드 묶음에 실려 온다"는 가정은 묶음을 다시 뽑기 전에 생긴 환경(prod)에서 깨졌다. 그래서 정다온(139)이 prod 에 없었다.

# Consequences

- 배포 잡이 두 묶음 파일을 매번 덮어쓴다. DB 를 직접 고친 내용은 다음 배포에서 묶음 내용으로 돌아간다. 백오피스 쓰기 경로가 생기면 DB 를 정본으로 돌린다(`docs/tech-debt.md` S1).
- 프로필·탐색·목록·검색·쇼츠·MY 목록의 캐릭터 이름은 해당 언어 카드를 읽는다. 캐릭터별 카드 번역이 없으면 기존 정본으로 내려간다.
- 윤채린을 켜려면 프로필 사진·단계 영상 세트·음성·chat-svc 챕터가 먼저 있어야 한다.

# Verification

프로필 응답의 새 항목·잠긴 TMI·언어별 덮어쓰기와 한국어 폴백, 패널의 언어별 한 벌과 폴백, 묶음 검증과 반복 적재를 검사한다. 실제 PostgreSQL 에서 107~109의 스키마 일치·제약·되돌리기와 배포 잡 적재를 검증한다.

힌디어 정본을 적재하는 신규 계약 테스트 두 건은 한국어 원문만 있던 묶음에서 먼저 실패했고, 힌디어 항목을 추가한 뒤 통과했다. 실제 로더로 두 번 적재해 카드의 언어별 유일성, TMI 잠금과 프로필 조회, 단계 UID 보존과 패널·선택지·도착 문구의 힌디어 제공을 확인한다. 원문에 한글이 있는 576개 필드를 번역했고, 원문에 한글이 없는 메타데이터는 값 비교로 보존을 확인했다.
