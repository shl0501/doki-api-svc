---
schema_version: "llmwiki-1.0"
id: "ADR-0028"
type: "decision"
title: "Interactive Stage Prelude and In-person Arrival"
description: "Extend intro panels with local reply choices and physical arrival while preserving stage identity and conversation progression ownership"
status: "draft"
owners:
  - "TBD"
tags:
  - "character"
  - "stage"
  - "story"
applies_to:
  - "app/models/character/character_stage_intro_panel.py"
  - "app/api/schemas/character.py"
  - "app/services/character/character_get.py"
  - "alembic/versions/106_interactive_stage_intro.py"
  - "alembic/versions/107_stage_intro_panel_locale.py"
  - "scripts/load_interactive_stage_stories.py"
  - "scripts/load_stage_intro_panels.py"
  - "data/approved_stage_stories.json"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-10-02-interactive-stage-story.md"
  - kind: "test"
    path: "tests/test_interactive_stage_stories.py"
  - kind: "test"
    path: "tests/migrations/test_interactive_stage_intro_migration.py"
related_docs:
  - "ADR-0019-stage-consolidation.md"
  - "ADR-0020-conversation-progression-ownership.md"
  - "../raw/2026-10-02-interactive-stage-story.md"
  - "ADR-0029-character-profile-card-and-content-locale.md"
verification: "corroborated"
created_at: "2026-10-02"
updated_at: "2026-10-04"
---
# Context

승인된 기존 열다섯 장면은 독백·연락·답장 선택·사진 세 장·실제 장소 도착으로 구성된다. 기존 패널의 세 타입만으로는 선택에 따른 반응과 도착 후 행동을 표현하지 못한다. 같은 장소에서 실제 만나는 컨셉이며 화면에 통화 수신 연출을 추가하지 않는다.

# Decision

기존 `character_stage_intro_panel`에 `MESSAGE`, `CHOICE`, `ARRIVAL`을 추가한다. `choices JSONB`는 CHOICE에만, `action_text VARCHAR(100)`은 ARRIVAL에만 존재한다. `label VARCHAR(200)`은 장소 표기다. 기존 PHOTO 이미지 규칙과 본문 규칙을 유지한다. 선택지는 2~4개이고 ID가 유일하며 문구·응답이 비어 있으면 API 검증과 콘텐츠 입력을 거절한다.

선택지 필드는 `id`, `text`, `response`, `response_type`이다. 응답 타입은 `MESSAGE` 또는 `MONOLOGUE`다. 연락처를 모르는 첫 만남은 상대가 보낸 메시지 대신 현장 속마음으로 표현한다. 화면은 미선택 CHOICE 다음 패널을 보류하고, 끝까지 읽으면 장소 도착 버튼을 연다. 도착 후 명시적 행동 또는 이야기 건너뛰기만 기존 대화 진입 함수를 호출한다. 도착 화면에서 돌아가도 선택과 읽은 내용은 유지한다.

선택은 화면 안에서만 반영한다. 채팅 턴·과금·목표 판정·단계 정산·chat-svc 프롬프트를 만들거나 수정하지 않는다. 실제 첫 음성 대사는 기존 chat-svc `opening:stream` 소관이다. 기획서의 첫 대사는 촬영·제작 제안이며 실제 AI 오프닝에 자동 반영되지 않는다.

`character_stage.id`, `stage_uid`, `stage_no`와 진행·정산 기록을 보존한다. 콘텐츠 입력은 캐릭터 handle과 단계 번호로 모든 대상을 먼저 검증하고 한 트랜잭션으로 패널·intro_story만 교체한다. 기존 intro_page는 폴백으로 유지한다.

## Cover and Prologue Preservation

`presentation JSONB`는 첫 패널에 표지 제목·부제·관계·출발 장소·시각·`prologue_panel_nos`를 보존한다. 도입 번호는 기존 MONOLOGUE를 가리키며 피드와 중복해서 표시하지 않는다. 표지를 열고 도입 독백 두 장을 각각 읽은 뒤 대화·선택·사진 화면으로 이동한다. 표지·도입에 머무를 때 뒤쪽 메시지 전달은 멈춘다. 도입에서 바로 가기는 메시지 화면으로만 이동하며 실제 통화 건너뛰기와 구분한다.

피드를 마친 뒤로 가기는 도입 마지막 장 → 첫 장 → 표지 순서로 돌아가고, 다시 진입해도 선택은 보존한다. 다른 단계 또는 새로운 진입은 표지에서 시작한다. presentation이 없는 기존 패널은 기존 피드 폴백을 따른다. WEB 개발 미리보기는 실제 UI 다음에 사진과 기획된 첫 인사를 예시로 보여줄 뿐 실제 통화 요청·AI 오프닝을 실행하지 않는다.

# Rollout

106은 스키마만 바꾼다(작업 브랜치에서는 103이었고 main 의 103~105 뒤로 번호를 옮겼다). 지원하는 WEB·iOS·Android 클라이언트를 먼저 제공해야 새 타입이 누락되지 않는다. 구버전은 모르는 타입을 건너뛰므로 새 선택과 도착 경험을 제공할 수 없다.

입력 스크립트 기본 동작은 읽기 전용 미리보기다. `--apply`에는 덮어쓸 수 없는 JSON 백업 경로를 요구한다. 열다섯 대상 중 하나라도 없으면 쓰기 전에 실패한다. 새 타입 콘텐츠 또는 presentation이 남으면 downgrade가 실패한다. 복구 절차는 `docs/stage-story-romance.md`를 따른다.

새 캐릭터의 직장 롤플레잉은 검토 시안이다. 이번 번들에는 신규 캐릭터·사진·영상·음성·프롬프트를 넣지 않는다. 기존 사진은 기존 CDN URL을 재사용한다. 유이·정다은도 시안 검토 후 별도 반영한다.

## Deploy Job Applies the Bundle (2026-10-04)

사용자 지시로 기존 다섯 명의 열다섯 단계와 윤채린 세 단계를 적용한다. 운영 DB 에 직접 접근하는 경로가 없으므로 배포 잡의 `scripts.load_stage_intro_panels` 가 `data/approved_stage_stories.json` 을 매 배포마다 (캐릭터, 단계, 언어) 단위로 전체 교체한다. 예전 웹툰 패널 내용은 이 스크립트에서 걷었고 git 이력이 복구 원본이다. 그 환경에 없는 캐릭터는 건너뛴다. 수동 적용 명령(`scripts.load_interactive_stage_stories --apply --backup`)은 그대로 남는다.

화면 내용의 정본은 이 묶음 파일과 DB 다. 앱은 받은 패널을 순서대로 그리므로 묶음을 고쳐 배포하면 앱을 다시 내지 않고 화면이 바뀐다.

사진이 아직 없는 단계는 묶음에 `photos_pending: true` 를 적고 PHOTO 패널 없이 글만 싣는다. 사진이 나오면 표시를 지우고 PHOTO 세 칸을 넣는다. 윤채린 세 단계가 이 상태다.

언어별 내용은 [ADR-0029](ADR-0029-character-profile-card-and-content-locale.md)의 `locale` 축을 따른다.

# Verification

API 왕복에서 선택 응답·장소·행동을 보존하고, 잘못된 선택을 거절하며, 반복 입력과 대상 누락에서 기존 ID·내용을 보존하는지 검사한다. 실제 PostgreSQL 전체 migration 체인에서 기존 패널 보존·JSONB와 모델 스키마 일치·제약·안전한 downgrade를 검증한다. 클라이언트의 빌드와 실제 WEB 화면의 선택 전 차단·도착 후 복귀·확대 사진 닫기·잠금·모바일 너비를 확인한다.
