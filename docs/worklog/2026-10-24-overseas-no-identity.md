# 해외 회원: 본인인증 없이 "18세 이상" 확인만

## 무엇을 바꿨나
api-svc feat/overseas-no-identity — `enforce_adult` 가 해외 접속이면 통과(빌링키 즉시 충전 등).
frontend feat/android-adult-self-declare — Android 성인 잠금이 서버 `adult_gate` 를 따라 해외는
"18세 이상인가요?" 예/아니요 → `POST /members/me/adult-self-declaration`.

## 왜
인도 광고 유입자가 성인 잠금을 누르면 KCP(한국 번호 전용)로 가서 열 수 없었다. 서버 콘텐츠 판정은
이미 해외 자기 신고(마이그레이션 119, `adult.overseas_self_declare_enabled`=true)를 지원했고 웹도
쓰고 있었는데, Android 앱만 사유를 무시하고 KCP 로 보냈다.

## 지금 진행 중인 것
Android 는 다음 빌드(1.0.47)부터. 1.0.46 은 이 변경 없이 검토 중.

## 다음 세션이 알아야 할 것
- 해외 판정은 CloudFront-Viewer-Country 헤더. 헤더가 없으면 KR(국내 규칙)로 떨어진다.
- 해외 자기 신고도 프로필 생년월일상 만 18세 이상이어야 한다(서버 `_adult_denial`). 생년월일 없는
  게스트는 못 연다 — 앱은 "18세 미만은 볼 수 없어요. 프로필 생년월일 확인" 토스트를 띄운다.
- 되돌리기: `adult.overseas_self_declare_enabled=false` 면 해외도 KCP 로 돌아간다(앱 빌드 불필요).
