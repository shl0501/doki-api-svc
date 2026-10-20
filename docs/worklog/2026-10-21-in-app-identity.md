# 2026-10-21 앱 안 KCP 본인인증 (api-svc + frontend)

## 무엇을 바꿨나

앱 WebView 용 본인인증 페이지 `GET /api/v1/identity/app-verify` 를 더했다 — api-svc `c4e3755`
(브랜치 `feat/in-app-identity-verify`). 앱 쪽은 frontend `feat/in-app-identity`(Android `ff3fadb`·iOS 커밋).

## 왜

대표 지시: 앱의 본인인증이 외부 브라우저로 웹 `/identity-verification` 을 열었고(앱 토큰이 없어 재로그인,
첫 화면이 동의 체크), 대표는 "앱 안에서 진짜 KCP 본인인증"을 원했다. 포트원 본인인증창은 브라우저 SDK 로만
뜨므로 서버가 페이지를 내리고 앱이 WebView 로 띄운다. 페이지는 토큰을 받지 않는다 — 앱이 두 주소
(`/app-verify/consent`, `/app-verify/done`)를 가로채 자기 토큰으로 동의 기록·`/identity/verify` 를 부른다.

## 지금 진행 중인 것

- 배포하지 않았다. 앱 새 빌드는 이 라우트가 올라간 서버에서만 동작한다.
- 실제 KCP 인증은 돌려 보지 않았다(실명 인증이라 대행하지 않음). 포트원 콘솔의 KCP 본인인증 채널 상태,
  `PORTONE_IDENTITY_CHANNEL_KEY` 가 dev·prod 컨테이너에 실제로 들어 있는지(`docker exec … printenv`)는 확인 필요.

## 다음 세션이 알아야 할 것

- 앱이 가로채는 경로 문자열(`/api/v1/identity/app-verify/consent`·`/done`)을 바꾸면 iOS·Android 가 같이 바뀌어야 한다.
- 인증 건 id 는 KCP 제약대로 영문·숫자 40자 이하(`identity` + 32 hex). 밑줄을 넣으면 KCP 가 거절한다.
- 되돌리기: `app/api/router.py` 의 `identity_app` 한 줄을 빼면 페이지가 사라진다. 앱은 원격 설정
  `app.identity_verification=false` 로 진입점을 숨긴다.
