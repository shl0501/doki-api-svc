# 웹툰 스테이지 인트로 패널 (088)

## 무엇을 바꿨나

`feat/stage-intro-panels` 브랜치 8c178b6. `character_stage_intro_panel` 테이블(088
마이그레이션) + `character.tagline` + 프로필 응답 `intro_panels`·`tagline` +
15편 적재 스크립트(`scripts/load_stage_intro_panels.py`).

## 왜

통화 직전 인트로를 "넘겨 읽는 4장"에서 웹툰(독백+사진 스크롤, 카톡 디자인)으로
바꾸기로 결정(2026-09-22). 핵심 요건은 **앱 재심사 없이 DB 만으로 콘텐츠·형식을
바꾸는 것** — 그래서 앱은 "패널을 순서대로 그리고 모르는 `type` 은 건너뛴다"는
렌더러 계약이고, 내용·순서·개수·형식이 전부 행이다. `intro`(기존 4장)는 구버전
앱 폴백으로 함께 서빙한다 — 패널이 채워진 단계만 새 형식으로 전환된다.

콘텐츠 정본(검수본)은 frontend 레포
`docs/prototypes/preview-character-lore-stages-webtoon.html`. 적재 스크립트는
여기서 자동 생성했다.

## 지금 진행 중인 것

- 브랜치 미푸시. dev 반영 절차: `alembic upgrade head` →
  `uv run python -m scripts.load_stage_intro_panels` (`--dry-run` 지원, 멱등).
- 신규 인물 컷 11장 미제작 — 적재 스크립트에 TODO 주석으로 위치·설명이 있다.
  제작되면 PHOTO 패널로 끼워 넣는다(스테이지 교체 방식이라 재실행하면 됨).

## 다음 세션이 알아야 할 것

- **통화 첫 대사는 여기 없다.** chat-svc `opening:stream` 소관 — 검수본의 첫 대사
  15개를 chat-svc 스테이지 오프닝 콘텐츠로 옮기는 작업이 남아 있다.
- 웹/앱 클라이언트의 패널 렌더러 구현이 남아 있다(검수 페이지의 카톡 디자인 이식).
- `PHOTO` 는 `image_url` 필수를 CHECK 로 강제한다 — 이미지 없는 사진 자리는 넣을
  수 없게 일부러 막은 것이니 완화하지 말 것.
- 새 panel_type 추가는 `ck_stage_intro_panel_type` CHECK 완화 마이그레이션 +
  `IntroPanelType` 갱신으로 한다. 구버전 앱은 모르는 타입을 건너뛰므로 안전.
- 되돌리기: `intro_panels` 행 삭제 → 앱이 즉시 기존 4장 인트로로 복귀.
  스키마 자체는 088 downgrade.
