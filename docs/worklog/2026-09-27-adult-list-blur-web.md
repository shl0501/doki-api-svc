# 성인 콘텐츠 — 웹은 목록에 내려 주고 흐림은 클라이언트가 (2026-09-27)

## 무엇을 바꿨나

feat/platform-audience-gate 위에 한 커밋. 목록 필터 축을 둘로 나눴다 —
`viewer_lists_adult()`(노출: 웹이면 인증 전에도 포함)와 기존
`viewer_sees_adult`(소비: 웹 + 인증 성인). explore·characters·shorts·gallery
목록이 전자로 옮겨 갔다.

## 왜

원래 설계는 "웹 + 인증 성인"만 목록에 ADULT 를 내려 줬는데, 사용자 결정이 바뀌었다:
**웹에서는 인증 전에도 보이되 모자이크(흐림)로, 누르면 성인인증으로 안내한다.**
앱은 스토어 정책(1.1.4)상 목록에서도 계속 숨긴다(헤더 없음 = 차단, 변화 없음).
재생·좋아요·통화·원본 열람은 여전히 `require_audience_access` 가 인증 성인을
요구한다 — 이 변경은 노출까지만이다.

흐림 UI 는 frontend(WEB) 커밋과 짝이다: `audience_rating` 을 보고
AdultLockOverlay(19 배지 + backdrop blur)를 얹고, 클릭하면
`/identity-verification`(게스트는 로그인)으로 보낸다.

## 지금 진행 중인 것

- 이 브랜치(feat/platform-audience-gate)는 아직 main 미머지. dev.dokilabs.com 에는
  **이전 커밋(c78d499)까지 배포되어 있다** — 지금 운영은 "웹도 인증 전이면 목록에서
  숨김"으로 동작 중. 이 커밋이 배포되어야 흐림 노출로 바뀐다.
- 웹 프론트는 X-Client-Platform 헤더 커밋이 frontend main 에 체리픽되어 있고
  (9f9f764), 흐림 UI 커밋이 그 뒤에 있다. 웹 재배포 필요.

## 다음 세션이 알아야 할 것

- 미인증 웹 사용자에게도 ADULT 항목의 미디어 URL 이 내려간다(흐림은 UX 게이트다).
  이것이 싫으면 목록 응답에서 잠긴 항목의 url 을 서버가 비워야 한다 — 지금은
  의도적으로 안 했다(사용자 결정: "그냥 모자이크").
- 전체 스위트 2039 passed. test_call_finalization_worker 1건은 타이밍 플래키
  (단독 실행 통과, 이 변경과 무관).

## 추기 (2026-09-27): 서지안 복권

서지안이 캐릭터 통째 ADULT 목록에 있었으나, 전수 검수 보드 데이터를 집계하면
빨강 0 · 노랑 1 · 정상 39 로 통째 지정의 근거가 없었다(다른 셋과 달리 스크립트
주석에 지정 사유도 없음). 사용자 확인을 받아 복권한다.

잡이 멱등 UPDATE 로 매 배포 덮어쓰므로, 목록에서 빼는 것만으로는 DB 가
돌아오지 않는다 — `RESTORED_CHARACTERS` 를 추가해 잡이 ALL 로 되돌리게 했다.
수동 DB 접근 없이 다음 api-svc 배포가 자동으로 되돌린다.
