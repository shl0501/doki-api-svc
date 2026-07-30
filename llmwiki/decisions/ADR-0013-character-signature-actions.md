---
schema_version: "llmwiki-1.0"
id: "ADR-0013"
type: "decision"
title: "Character Signature Actions (user-triggered call interactions)"
description: "Character-specific signature actions triggered by explicit button clicks in the video call, stored in a dedicated character_action table (not character_video)"
status: "draft"
owners:
  - "TBD"
tags:
  - "schema"
  - "video"
  - "call"
  - "design"
applies_to:
  - "app/models/character/character_action.py"
  - "app/services/character/action.py"
  - "app/api/routes/admin.py"
  - "app/api/routes/characters.py"
  - "app/static/actions.html"
  - "alembic/versions/020_add_character_action.py"
source_refs:
  - kind: "human"
    ref: "사용자 요청 — 영상통화에서 캐릭터마다 고유 행동 몇 개를 두고, 채팅이 아니라 클릭으로 명시적으로 발동"
related_docs:
  - "ADR-0012-call-video-play-type.md"
  - "ADR-0003-erd-v2-restructure.md"
verification: "corroborated"
created_at: "2026-07-26"
updated_at: "2026-07-27"
review_after: "2027-01-26"
---
# Context

영상통화에서 캐릭터마다 몇 개의 고유 행동(signature action)을 두고자 한다. 이 행동은 AI가 자동으로 고르는 것이 아니라, 유저가 통화 화면의 버튼을 눌러 명시적으로 발동한다. 예: "머리 쓰다듬기", "하트 뿅" 같은 캐릭터별 상호작용.

# Problem

유저가 클릭으로 발동하는 캐릭터별 행동을 저장·조회·재생해야 한다. 기존 `character_video`(AI 선택용 카탈로그, ADR-0012)로 표현할 수 있는지, 아니면 별도 구조가 필요한지 결정한다.

# Decision Constraints

- 행동은 **유저 클릭**으로 발동한다(AI trigger 매칭 아님). 따라서 버튼에 노출할 표현 정보(이름·아이콘·순서)가 필수다.
- 행동은 **캐릭터별 고유**다. 어떤 캐릭터는 있고 어떤 캐릭터는 없다.
- 영상 저장은 기존 `media`/`file_store` 파이프라인을 재사용한다(ADR-0007).
- 재생 전환은 통화 화면의 기존 크로스페이드(idle↔speaking↔reaction, ADR-0012)를 재사용한다.

# Decision

- **전용 테이블 `character_action` 신설**. `character_video`를 확장하지 않는다.

  ```
  character_action
    id            BIGINT PK
    character_id  → character(id) ON DELETE CASCADE   (캐릭터별 고유)
    media_id      → media(id)     ON DELETE CASCADE   (재생할 행동 영상)
    label         VARCHAR         "머리 쓰다듬기" (버튼 이름, 필수)
    icon          VARCHAR NULL    버튼 아이콘(SF Symbol 등)
    description   TEXT NULL       설명
    sort_order    INTEGER NULL    버튼 배치 순서
    is_active     BOOLEAN         노출 여부(default true)
  ```

- **조회 API**: `GET /api/v1/characters/{id}/actions` — is_active 행동을 sort_order 순으로 반환(label·icon·영상 URL).
- **발동**: 유저가 버튼 클릭 → 해당 행동 영상 재생(reaction처럼 1회) → 현재 무드 idle로 복귀. 발동 자체는 클라이언트 재생이므로 별도 서버 호출은 선택(로깅·과금 붙일 때 추가).
- **과금·TTS는 지금 범위 밖**. 무료·영상만. 향후 확장 여지를 남긴다(아래 Reconsider).

# Decision Rationale

- 행동은 `label`·`icon`·`sort_order` 같은 유저 노출 정보가 필수인데, 이를 `character_video`에 넣으면 AI 카탈로그 수백 행에서 전부 null이 되는 죽은 컬럼이 된다.
- AI 선택(trigger 매칭)과 유저 클릭(버튼)은 조회 경로·의미가 완전히 달라, 한 테이블에 섞으면 쿼리와 계약이 지저분해진다.
- 별도 테이블이면 과금(cost_credits)·쿨다운을 나중에 자연스럽게 붙일 수 있다.
- 영상 저장·재생 전환은 기존 자산(media/file_store, 통화 크로스페이드)을 그대로 재사용하므로 신규 비용이 작다.

# Alternatives Considered

- `character_video`에 `play_type='action'` + label/icon/sort_order 컬럼 추가(확장).
- `character_video`를 그대로 쓰고 trigger로 매칭(별도 표현 정보 없이).
- 행동을 코드/설정(persona json)에 하드코딩.

# Why Alternatives Are Not Selected Now

character_video 확장은 죽은 컬럼과 의미 혼합을 낳는다. trigger 매칭은 유저 버튼 UI에 필요한 이름·아이콘·순서를 담지 못한다. 하드코딩은 캐릭터별 관리(admin 업로드)와 맞지 않는다.

# Evidence

- 구현됨. `character_action` 신설(마이그레이션 020, 라이브 적용). storage CATEGORIES에 `actions` 추가.
- admin: `POST/GET/DELETE /admin/characters/{id}/actions`(영상 업로드 + label·icon·sort_order). 관리 화면 `/admin/actions`(actions.html).
- 공개: `GET /api/v1/characters/{id}/actions`(활성 행동 순서대로).
- `tests/routes/test_actions.py` — 생성·순서 append·admin/공개 목록·삭제·label 필수·404 검증(151 passed).
- 재생 전환 재사용 근거: iOS `CallSessionVideoPlayerView`의 대기(idle) 루프 + 응답 재생 구조(ADR-0012).

# Accepted Downsides And Technical Debt

- 발동 로깅·통계는 아직 없다(클라 재생만). 필요 시 발동 기록 테이블 또는 이벤트를 추가한다.
- 과금·쿨다운·TTS 대사는 미구현. 스키마에 열어두되 지금은 넣지 않는다.

# Must Preserve

- 행동은 유저 클릭 발동이며 AI trigger 매칭과 분리한다.
- 행동 영상 재생 후 현재 무드 idle로 복귀(ADR-0012 전환 규약 준수).

# Reconsider When

- 행동에 크레딧 과금을 붙일 때 → `cost_credits`(+credit 도메인 연동), `cooldown_sec` 추가.
- 행동에 캐릭터 대사(TTS)를 붙일 때 → `line`(대사 텍스트) 추가 후 TTS 파이프라인 연동.
- 발동 통계·랭킹이 필요할 때 → 발동 기록 테이블 신설.

# Related Code And Documents

- `app/models/character/character_action.py`, `app/services/character/action.py`
- `app/api/routes/admin.py`(actions CRUD), `app/api/routes/characters.py`(`/actions` 공개), `app/static/actions.html`(관리 화면)
- `alembic/versions/020_add_character_action.py`
- 재사용: `app/models/media/media.py`·`file_store.py`(ADR-0007), 통화 재생(ADR-0012)
- [ADR-0012 Call Video play_type](ADR-0012-call-video-play-type.md), [ADR-0003 ERD v2](ADR-0003-erd-v2-restructure.md)

# Open Questions

- 행동 개수 상한(캐릭터당 몇 개까지 버튼 노출)은 제품 UI가 정해지면 확정한다.
