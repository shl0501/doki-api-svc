# 안드로이드 새 화면 스위치를 끈다 (177)

## 무엇을 바꿨나
마이그레이션 177 `177_redesign_switches_off`: `android.home_enabled`·`home.ranking_enabled`·
`android.shorts_v2_enabled`·`android.shorts_play_first_enabled` 를 false 로. 커밋은 이 문서와 같은 커밋.

## 왜
- 사용자 지시(2026-11-04): 새 홈·새 쇼츠 화면이 든 안드로이드 빌드를 실제 사용자에게 배포한다. 스위치가
  켜진 채면 배포 순간 모두가 새 화면을 보게 된다. 빌드 출시와 화면 공개를 분리하는 원칙대로 끄고 낸다.
- 169·170·175 로 켰던 것과 같은 방식(운영 토큰 없이 PR 머지만으로)이다.

## 끄지 않은 것
- `shorts.feed_unseen_first`(172): 화면이 아니라 모든 앱의 쇼츠 순서. 이미 전원에게 적용 중이라 그대로 둔다.
- 테스터 목록 `android.home_member_ids`·`android.shorts_v2_member_ids`·`android.shorts_play_first_member_ids`:
  손대지 않는다. 목록에 든 회원은 계속 새 화면을 본다.
- 홈 배너 행(171·173): 새 홈에서만 보이므로 남겨 둔다.

## 다음 세션이 알아야 할 것
- main 머지 = dev(실서버) 자동 배포다. 머지 순간 1.0.55 이상 앱의 홈·쇼츠가 옛 화면으로 돌아간다.
- 다시 켜려면 downgrade 가 아니라 같은 모양의 새 마이그레이션(값 true)을 쓴다.
