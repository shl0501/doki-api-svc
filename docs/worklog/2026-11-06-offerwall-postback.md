# 오퍼월(무료 충전소) 포스트백 — 꺼진 채로 들인다

## 무엇을 바꿨나
공급자 무관 오퍼월 포스트백 `GET|POST /api/v1/offerwall/{provider}/postback` 과 띄울 목록
`GET /api/v1/offerwall/providers`, 지급 표 `offerwall_reward`, 정책 값 `offerwall.providers`(기본 `{}`)를
더했다(migration 183, 브랜치 `feat/offerwall-postback`, 커밋 전 — 해시는 PR 참고). 켜는 법은 `docs/offerwall.md`.

## 왜
핀크럭스·TNK·애드팝콘 같은 국내 오퍼월로 무료 크레딧을 주려는데 네트워크 사양은 아직 없고 가입도 나중이다.
그래서 네트워크에 묶지 않고, 파라미터 이름·서명 방식·허용 IP·상한을 `app_config` 로, 시크릿만 환경 설정
`OFFERWALL_SECRET_<키>` 로 두어 코드 변경 없이 켜게 했다.

- 회원 식별자는 회원 번호다. 회원 모델에 추측할 수 없는 공개 식별자가 없고, 스토어용 `appAccountToken` 은
  비밀 없는 해시라 추측할 수 있고 거꾸로 찾을 수도 없다. 새 칸은 더하지 않았다.
- 모르는 회원·보상 범위 밖은 「처리 못 한 알림」 행 + **400** 이다. ADR-0035 X10 의 다른 콜백(행 + 2xx)과 다르다 —
  오퍼월은 성공 응답을 지급 완료로 읽는다. ADR-0035 X10 에 예외로 적었다.
- 크레딧은 출석·피드백처럼 무상·만료 없음이다.

## 지금 진행 중인 것
- 서명 공식(값 이어 붙이기 + 시크릿, md5/sha256, 또는 HMAC-SHA256)은 자리만 잡은 것이다. 네트워크 사양을 받으면
  `app/services/credit/offerwall.py` 의 `_signature` 와 파라미터 기본값을 맞춘다.
- 웹 화면(무료 충전소 버튼)은 다른 세션이 `GET /api/v1/offerwall/providers` 에 기대어 만든다.
- 운영에 시크릿·설정을 넣은 곳은 아직 없다. dev 서버가 실유저 서버라 설정을 켜는 순간 열린다.

## 다음 세션이 알아야 할 것
- 포스트백 라우트는 `app/api/route_guards.py` 의 `CALLBACK_GUARDS` 에 의존성 `verified_offerwall_postback` 으로
  올라가 있다(무인증 쓰기 목록이 아니다). 의존성을 떼면 `tests/test_route_guard_contract.py` 가 깨진다.
- 허용 IP 는 `request.client.host`(uvicorn 이 믿는 프록시의 `X-Forwarded-For` 만 반영)로 본다. 직접
  `X-Forwarded-For` 를 읽지 않는다 — 위조된다.
- `offerwall_reward` 는 회원과 함께 지워진다(`retention.DELETED_WITH_MEMBER`). 지급 사실은 원장이 당사자 기준으로 남긴다.
- 되돌리기: 공급자 `enabled` 를 false 로(코드 그대로). 스키마까지는 `alembic downgrade 182_unprocessed_callback`
  — 표와 설정 행이 지워지고 원장은 남는다.
- 같은 거래 id 의 재전송은 회원·보상이 달라도 `dup_body` 로 끝난다(먼저 온 것만 지급).
