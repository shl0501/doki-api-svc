# 2026-10-05 dev 에서 윤채린을 보이게 한다

## 무엇을 바꿨나

마이그레이션 `111_dev_show_yoon_chaerin` — dev 에서만 `is_active = true`. 커밋 해시는 PR 본문.

## 왜

사용자 지시. 대표 사진·프로필 카드·만남 전 이야기는 이미 dev 에 있다.

## 지금 진행 중인 것

- 통화 영상·음성·chat-svc 챕터가 없어 `call_enabled`·`chat_enabled` 는 꺼 둔다. 통화 버튼은 비활성이다.
- 탐색 영상(explore_video)이 없어 탐색 스와이프에는 안 나온다. 목록·프로필에만 나온다.

## 다음 세션이 알아야 할 것

- 되돌리기: `alembic downgrade 110_clip_pick_guide` (dev 에서만 `is_active = false` 로 돌린다).
- 운영(prod)에는 영향이 없다. 운영에 내보낼 때는 별도 결정이 필요하다(대표 사진 심사 위험 포함).
