# 2026-11-06 관계 호칭 문구·새 캐릭터 프로필 카드 번역

## 무엇을 바꿨나

- `bb9b8952` — `185_partner_ui_copy`: 관계 호칭(남자친구·연인) 화면 문구 19개를 `ui.copy` 에 ko·en·ja·hi·es·yue 로 싣는다.
- 다음 커밋 — `data/character_profile_cards.json` 에 새 캐릭터 5명(서도하·백이준·권태윤·윤채이·차유건)의 ko·en·ja·es·hi·yue 카드 30장.

## 왜

- partner 호칭이 응답에 실리면서 남자 캐릭터 화면이 「남자친구」, 섞인 목록이 「연인」 문구를 쓴다. 앱에 광둥어 번역이 없어서 서버 문구표로 채운다. en·ja·hi·es 는 안드로이드 번역표(`frontend-partner/AND/.../{Japanese,Hindi,Spanish}Translations.kt`)와 같은 값이다.
- 새 캐릭터 5명은 카드가 없어 해외 언어에서 이름·소개가 한국어로 보였다. 남자 3명 ko 카드는 api-svc-idol 작업 사본의 초안을 그대로 썼고, 애니 2명 ko 카드는 새로 썼다.

## 지금 진행 중인 것

- PR #283 의 `185_ui_copy_yue` 도 `184_offerwall_tnk_testers` 를 잇는다. 둘 다 main 에 들어가면 head 가 갈라지므로, 나중에 머지되는 쪽이 `down_revision` 을 앞의 것으로 바꾸고 번호를 186 으로 올린다(`tests/migrations/test_clean_rollout_chain.py` 단언도 함께).

## 다음 세션이 알아야 할 것

- 프로필 카드는 마이그레이션이 아니라 배포 잡 `stage-intro-panels`(`scripts/load_stage_intro_panels.py`)가 매 배포 (캐릭터, 언어) 단위로 지우고 다시 넣는다. 이미 등록된 캐릭터에도 다음 배포에 적용된다. 카드 쓰기 경로(어드민)가 없으므로 덮일 운영자 편집도 없다.
- 되돌리기: 문구는 `alembic downgrade 184_offerwall_tnk_testers`(이 리비전이 넣은 값과 같은 것만 지운다). 카드는 묶음에서 해당 항목을 빼도 DB 행은 남는다 — 로더는 묶음에 없는 행을 지우지 않는다. 지우려면 행을 직접 삭제해야 한다.
