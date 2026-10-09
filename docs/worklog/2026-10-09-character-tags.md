# Character Tags in Profile Card — 2026-10-09

## 무엇을 바꿨나

캐릭터 해시태그를 `character_profile_card.tags`(언어별, migration `133_profile_card_tags`)로 옮기고 `/explore`·프로필 응답에 싣는다. 커밋 `1686b93`(브랜치 `feat/character-tags`, push 안 함).

## 왜

- 앱·웹·Android 는 `tags`(최대 4개)로 `#칩`을 그리고, 비면 한국어 `hobby` 문장에서 낱말을 뽑는다. 탐색의 `tags` 는 탐색 영상의 media_tag 였는데 실제로 늘 비어 있어 모든 언어에서 한국어 hobby 낱말이 칩으로 나갔다.
- 태그는 신상과 같은 "언어별 저작 콘텐츠"라 별도 표 대신 이미 언어 축과 배포 잡 적재 경로가 있는 프로필 카드에 둔다(ADR-0029).
- 규칙(≤4개, 1~12자, `#` 없음, 공백만 금지)은 PostgreSQL CHECK 로 건다. jsonpath(`jsonb_path_exists`)는 IMMUTABLE 이라 CHECK 에 쓸 수 있다. 로더가 같은 규칙과 중복을 먼저 본다.

## 지금 진행 중인 것

- 태그 초안 128개(8명 × ko/en/ja/hi × 4)는 **사용자 검토 전**이다. 검토표: `docs/content/2026-10-09-character-tags-draft.md`. 고칠 때는 `data/character_profile_cards.json` 의 카드 `tags` 만 고치면 된다.
- 내린 캐릭터 유이·정다은은 프로필 카드가 없어 태그도 없다.
- 클라이언트는 아직 `/explore` 에 `locale` 을 보내지 않는다. 로그인 회원은 `content_locale` 로 자동 선택되고, 비로그인은 `ko` 다.

## 다음 세션이 알아야 할 것

- 배포 순서: migration 133 → `stage-intro-panels` 잡(`scripts/load_stage_intro_panels.py`). 133 없이 새 로더를 돌리면 `tags` 컬럼이 없어 적재가 실패한다. 로더는 카드를 (캐릭터, 언어) 단위로 통째로 지우고 다시 넣으므로 반복 실행해도 같다.
- 되돌리기: `alembic downgrade 132_story_image_media` 는 CHECK 와 컬럼만 지운다(카드 행은 남는다). 그 뒤에는 `data/character_profile_cards.json` 에 `tags` 가 남아 있으면 로더가 컬럼을 못 찾으므로 JSON 의 `tags` 도 함께 빼야 한다.
- 12자 제한은 코드 포인트 기준이다. 힌디어는 결합 문자(nukta·matra)가 길이를 먹어 금방 넘는다.
- 다음 마이그레이션은 `tests/migrations/test_clean_rollout_chain.py` 의 head 단언을 133 뒤로 옮겨야 한다.
- 탐색의 이름·소개 같은 신상은 여전히 한국어다. 언어를 따르는 것은 `tags` 하나뿐이다.
