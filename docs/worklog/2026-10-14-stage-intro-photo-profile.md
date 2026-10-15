# 만남 전 이야기 PHOTO 패널에 `profile`(프로필 사진 훔쳐보기) — 마이그레이션 141

## 무엇을 바꿨나
PR #135 에 추가한 커밋. `character_stage_intro_panel.profile` JSONB(마이그레이션 `143_stage_intro_panel_profile`),
API `stages[].intro_panels[].profile`, 로더, 한지우 1단계 데이터(ko·en·ja·hi). 짝 앱 PR: frontend #135.

## 왜
사용자가 체험 화면에서 "카톡 프로필 사진을 눌러 보는" 연출을 골랐다. 앱 재심사 없이 데이터만으로 켜고 끄도록
패널 필드로 만들었다(앱은 `profile` 이 있는 PHOTO 만 훔쳐보기로 그린다).

## 지금 진행 중인 것
- 스토리 검수 중 — 수정이 이 PR 에 계속 쌓인다.
- 마이그레이션 테스트는 로컬에서 skip(MIGRATION_TEST_DATABASE_URL 없음). CI Postgres 에서 돈다.

## 다음 세션이 알아야 할 것
- 배포 순서: **앱(frontend #135) 먼저**. 옛 앱은 profile 패널을 평범한 사진 메시지로 보인다.
- downgrade 는 profile 이 실린 행이 있으면 멈춘다 — 데이터에서 profile 을 먼저 빼고 배포한 뒤 내린다.
- 이야기 순서 테스트는 profile 사진을 '첫 사진'으로 치지 않는다(채팅방 안에서 열렸다 닫힘).

## 추가: 확정 스토리 반영 (2026-10-14)
- 사용자 검수 확정본(image-pipeline `story_studio`)을 넣었다: 강하린 1, 이하은 1·3, 이서연 1, 한소민 1~3 (ko·en·ja·hi, 새 사진 18장),
  윤서린 1~3 (ko, photos_pending).
- 서지안(옆집 배우 지망생 새 컨셉)·남규리(2단계 다리 위 재회)는 사진이 없어 아직 넣지 않았다 — 지금 라이브 판이 그대로 나간다.
- 테스트 규칙 완화: 프롤로그 1~N 연속(하은 3단계 1~4), 서연 1단계는 채팅으로 사진을 받는 편이라 '첫 사진 뒤 문자 금지' 예외.
