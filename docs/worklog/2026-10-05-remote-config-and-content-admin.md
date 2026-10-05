# 앱 운영 값의 원격 설정화 · 유료 콘텐츠 운영 API — 2026-10-05

## 무엇을 바꿨나
마이그레이션 `115_remote_config_admin` 으로 앱에 박혀 있던 운영 값을 `app_config` 에 넣고,
`/api/v1/admin/content` 운영 API 를 추가했다. 클라이언트 PR: frontend #64(웹), iOS·Android PR 은 별도.

## 왜
앱(iOS·Android)은 값 하나를 바꿔도 새 빌드와 스토어 재심사가 필요하다. 특별행동 탭 이름은 App Store
반려로 이미 한 번 바꿨다. 유료 콘텐츠의 유료·무료·가격·노출도 앱·웹을 고치지 않고 바꿀 수 있어야 한다.

- 넣은 값은 **오늘 앱에 박힌 값 그대로** — 배포해도 화면이 바뀌지 않는다.
- 통화 가격(`price.call_credit_cost` 등)은 넣지 않았다. 서버가 통화에 크레딧을 받지 않으므로
  값을 넣으면 받지도 않는 가격이 화면에 뜬다.
- 음성 감지는 앱(`voice.gate`)과 웹(`voice.gate.web`) 기준이 달라 키를 나눴다.
- 말하기 영상 스위치(`call.play_speaking_clip`)는 넣지 않았다. iOS 상수는 실제로 쓰이지 않았고,
  서버는 이미 말하기 영상을 고르지 않는다 — 값을 넣으면 나중에 읽는 앱이 뜻밖에 꺼질 수 있다.
- 결제 켜기/끄기는 원격으로 빼지 않았다. 심사 때 보지 않은 결제 기능을 원격으로 켜는 것은
  App Store 가이드라인(숨은 기능) 위반 위험이 있다 — 결제는 빌드로 켠다.

## 운영 방법
인증 헤더 `X-Admin-Token: $ADMIN_API_TOKEN`(admin_payments 와 같다).

```bash
H="X-Admin-Token: $ADMIN_API_TOKEN"; B=https://dev.dokilabs.com/api/v1/admin/content
curl -H "$H" "$B/shorts?character_id=6"                                         # 목록(내린 것 포함)
curl -H "$H" -X PATCH "$B/shorts/120" -H 'Content-Type: application/json' -d '{"is_paid":true,"credit_price":40}'
curl -H "$H" -X PATCH "$B/shorts/120" -H 'Content-Type: application/json' -d '{"credit_price":55}'   # price_version 이 오른다
curl -H "$H" -X PATCH "$B/shorts/120" -H 'Content-Type: application/json' -d '{"is_paid":false}'
curl -H "$H" -X DELETE "$B/shorts/120"                                          # 내림(같은 미디어 게시글도 함께)
curl -H "$H" -X PATCH "$B/shorts/120" -H 'Content-Type: application/json' -d '{"is_active":true}'     # 되돌리기
curl -H "$H" -X PATCH "$B/actions/31" -H 'Content-Type: application/json' -d '{"is_paid":true,"credit_price":20,"action_category":"private"}'
curl -H "$H" -X PUT "$B/config/game.call_turn_limit" -H 'Content-Type: application/json' -d '{"value":"12"}'
```

- 숏츠와 같은 미디어의 게시글은 같은 콘텐츠다 — 노출·등급·캡션을 함께 바꾼다.
- 지우지 않고 내린다. 산 사람의 권한·좋아요가 남는다.
- 새 콘텐츠 업로드는 지금처럼 `scripts/load_content_media.py` 배포 잡이다.

## 다음 세션이 알아야 할 것
- 앱이 새 키를 읽는 것은 iOS·Android PR 이 스토어에 나간 뒤부터다. 그 전 빌드는 박힌 값을 쓴다.
- `action.categories` 에 없는 분류 id 를 행동에 적으면 앱은 첫 탭에 넣는다. 새 탭을 만들려면
  분류 id 를 행동에 적고 `action.categories` 에 항목을 더한다.
- 되돌리기: 115 downgrade 는 넣은 키를 지우고 두 비공개 키를 다시 비공개로 돌린다. 운영자가 먼저
  넣어 둔 같은 이름의 키는 upgrade 가 덮지 않는다.
