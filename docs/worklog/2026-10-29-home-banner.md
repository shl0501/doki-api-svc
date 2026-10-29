# 2026-10-29 안드로이드 홈 탭 — 배너·캐릭터 카드 칸·스위치

## 무엇을 바꿨나
migration 158 로 `home_banner` 표와 설정 두 행(`android.home_enabled`, `home.new_character_ids`)을 넣고,
앱용 `GET /api/v1/home/banners`, 운영용 `GET|POST /api/v1/admin/content/banners`,
`PATCH /api/v1/admin/content/banners/{id}` 를 더했다. 캐릭터 목록 카드에 `tagline`·`age`·`job`·`badge` 칸을
더했다. 커밋 4acb57b. 홈 칩(157, `2026-10-29-character-category.md`) 위에 쌓인다.

## 왜
홈 배너(새 캐릭터·새 기능·이벤트)를 앱에 박으면 바꿀 때마다 심사를 다시 받는다. 글자(언어별)·그림·누르면
갈 곳·기간을 행으로 둔다. `link.type` 은 앱이 모르는 값이면 무시하게 약속해, 서버에 새 종류를 먼저 넣어도
옛 앱이 깨지지 않는다.

## 지금 진행 중인 것
- 안드로이드 홈 화면(frontend `feat/android-home`)이 이 계약으로 만들어지는 중이다.
- 배너는 하나도 넣지 않았다. 운영 API 로 넣는다.

## 다음 세션이 알아야 할 것
- `android.home_enabled` 는 서버가 읽지 않는다. 앱이 읽는 공개 스위치이고 처음 값은 false — 켜기 전까지
  안드로이드는 지금처럼 탐색이 첫 탭이다.
- 카드의 새 칸은 옛 앱이 읽지 않는다(추가만 했다). `tagline`·`job` 은 요청 언어 프로필 카드 → ko 카드 →
  캐릭터 정본 순으로 고른다(`PUBLIC_FIELDS` 에 tagline 을 더했다).
- 되돌리기: `alembic downgrade 157_character_category` — 표와 설정 두 행을 지운다. 코드도 함께 되돌린다
  (카드가 `home.new_character_ids` 를 읽으므로 행이 없으면 목록이 500).
