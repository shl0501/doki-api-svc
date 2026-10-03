---
schema_version: "llmwiki-1.0"
id: "ADR-0029"
type: "decision"
title: "Character Profile Card and Content Locale for Authored Content"
description: "Add a per-locale profile card table with staged TMI, a locale axis on intro panels with Korean fallback, and register Yoon Chaerin hidden with deterministic identifiers"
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
  - "scripts/load_stage_intro_panels.py"
  - "data/character_profile_cards.json"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-10-04-profile-card-and-content-locale.md"
  - kind: "test"
    path: "tests/test_character_profile_card.py"
  - kind: "test"
    path: "tests/migrations/test_profile_card_and_chaerin_migration.py"
related_docs:
  - "ADR-0011-character-profile-fields.md"
  - "ADR-0023-account-content-locale.md"
  - "ADR-0028-interactive-stage-story.md"
  - "../raw/2026-10-04-profile-card-and-content-locale.md"
verification: "corroborated"
created_at: "2026-10-04"
updated_at: "2026-10-04"
---
# Context

사용자는 윤채린을 등록하고, 기존 다섯 명과 윤채린에 만남 전 이야기를 적용하고, 캐릭터마다 TMI 같은 신상을 넣어 프로필 카드에 보이게 하라고 했다. 이어서 이 화면들이 DB·백엔드만 고쳐도 바뀌어야 하고 영어·일본어도 실을 수 있어야 한다고 했다. 지금까지 캐릭터 신상과 패널은 한국어 한 벌뿐이었다.

# Decision

## Content Locale Axis

저작 콘텐츠의 언어는 계정의 콘텐츠 언어(ADR-0023의 `ko | en | ja`)를 따른다. 캐릭터가 말하는 언어와 같은 축이며 화면 언어(`preferred_locale`)와 다르다.

- `GET /api/v1/characters/{id}` 는 선택 쿼리 `locale` 을 받는다. 없으면 로그인 회원의 `content_locale`, 비로그인은 `ko` 다. 허용값 밖은 422다. 응답의 `content_locale` 이 실제로 고른 언어다.
- `character_stage_intro_panel.locale` 을 더하고 유일성 키를 `(character_stage_id, locale, panel_no)` 로 바꾼다. 단계마다 한 벌만 준다. 요청한 언어의 벌이 있으면 그것을, 없으면 한국어 벌을 준다. 두 언어의 패널을 섞지 않는다.
- 번역은 묶음 파일에 같은 모양의 항목을 `"locale": "en"` 처럼 더해 싣는다. 번역이 없는 동안 모든 언어가 한국어 내용을 받는다.

## Profile Card Table

`character_profile_card` 는 캐릭터와 언어마다 한 줄이다.

- 새 항목: `mbti`, `favorite_foods`, `favorite_drink`, `dislikes`, `ideal_date`, `everyday_habit`, `tmi_items`.
- 기존 항목의 번역: `name`, `tagline`, `description`, `job`, `hobby`, `likes`, `tmi`. 한국어 줄에서는 비워 두고 정본은 계속 `character` 다.
- 응답은 칸마다 요청한 언어 → 한국어 카드 → `character` 컬럼 순으로 고른다.

`tmi_items` 는 `[{"text", "reveal_stage"}]` 다. 회원의 관계 단계가 `reveal_stage` 에 못 미치면 그 줄은 `locked: true` 이고 `text` 가 없다. 문장은 열린 뒤에만 내려간다. 기존 `tmi` 한 줄은 구버전 앱을 위해 그대로 내려간다.

## Yoon Chaerin Registration

109가 윤채린(`yoon-chaerin`)과 관계 단계 세 개를 넣는다. 사진·영상·음성·chat-svc 콘텐츠가 없으므로 `is_active`·`call_enabled`·`chat_enabled` 가 모두 꺼진 채다. 목록·탐색·쇼츠에 나오지 않는다. id 를 직접 넣은 프로필 조회는 열린다(내린 캐릭터의 기존 동작이며 유이·정다은도 같다). 통화할 단계가 없으므로 만남 전 이야기는 응답에 실리지 않는다.

`character_uid` 와 `stage_uid` 는 이름에서 만든 UUID(v5)를 마이그레이션에 적는다. 환경마다 값이 달라지면 chat-svc 콘텐츠가 한 환경에서만 맞기 때문이다. 캐릭터 id 와 단계 id 는 그 DB 의 다음 번호다.

빈 DB 에서는 등록하지 않는다. 새 환경은 이 뒤에 시드가 id 를 직접 넣으므로, 먼저 번호를 받으면 시드 행과 겹쳐 시드가 그 행을 건너뛴다. 새 환경에는 다음 시드 묶음에 실려 온다.

# Consequences

- 배포 잡이 두 묶음 파일을 매번 덮어쓴다. DB 를 직접 고친 내용은 다음 배포에서 묶음 내용으로 돌아간다. 백오피스 쓰기 경로가 생기면 DB 를 정본으로 돌린다(`docs/tech-debt.md` S1).
- 탐색·목록·쇼츠의 캐릭터 이름과 소개는 아직 번역을 읽지 않는다. 이번 범위는 프로필 응답과 만남 전 이야기다.
- 윤채린을 켜려면 프로필 사진·단계 영상 세트·음성·chat-svc 챕터가 먼저 있어야 한다.

# Verification

프로필 응답의 새 항목·잠긴 TMI·언어별 덮어쓰기와 한국어 폴백, 패널의 언어별 한 벌과 폴백, 묶음 검증과 반복 적재를 검사한다. 실제 PostgreSQL 에서 107~109의 스키마 일치·제약·되돌리기와 배포 잡 적재를 검증한다.
