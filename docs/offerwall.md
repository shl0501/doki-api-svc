# 오퍼월(무료 충전소) 켜는 법

회원이 외부 오퍼월(핀크럭스·TNK·애드팝콘 등)에서 미션을 마치면, 네트워크가 우리 서버에 포스트백을 보내고
서버가 거래 하나에 한 번 무상 크레딧(만료 없음)을 준다. 기본은 **모두 꺼져 있다**(`offerwall.providers = {}`).
코드 변경 없이 아래 셋으로 켠다. 구현은 `app/services/credit/offerwall.py`, 규칙은
`llmwiki/domains/credit-commerce.md` 의 Offerwall Reward.

## 1. 시크릿을 환경 설정에 넣는다

네트워크가 발급한 포스트백 서명 키를 `OFFERWALL_SECRET_<공급자 키 대문자>` 로 넣고 재기동한다.

```
OFFERWALL_SECRET_PINCRUX=<네트워크가 준 키>
```

`pincrux`·`tnk`·`adpopcorn` 은 `app/config.py` 에 선언돼 있다. 다른 키(예: `buzzvil`)도 같은 이름 규칙의
환경변수(`OFFERWALL_SECRET_BUZZVIL`)를 컨테이너에 넣으면 읽는다. 들어갔는지는 파일이 아니라
`docker exec <api 컨테이너> printenv OFFERWALL_SECRET_PINCRUX` 로 확인한다. 공급자를 켰는데 시크릿이 비면
포스트백은 503 이다(네트워크가 재전송하므로 넣고 나면 지급된다).

시크릿은 `app_config` 에 넣지 않는다 — DB 행은 운영 화면·백업으로 퍼진다.

## 2. `app_config.offerwall.providers` 를 고친다

공급자 키(소문자·숫자·`_`, 32자 이하)마다 객체 하나. 값은 30초 안에 반영된다. 관리 API 로 넣으면 형식이
틀린 값은 422 로 거절된다.

```json
{
  "pincrux": {
    "enabled": true,
    "title": "무료 충전소",
    "launch_url": "https://<네트워크 오퍼월 주소>?uid={user_key}",
    "user_param": "user_id",
    "txn_param": "transaction_id",
    "reward_param": "reward",
    "sign_param": "sign",
    "sign_fields": ["user_id", "transaction_id", "reward"],
    "sign_algo": "md5",
    "allowed_ips": ["203.0.113.10", "198.51.100.0/24"],
    "max_reward": 1000,
    "ok_body": "OK",
    "dup_body": "OK"
  }
}
```

| 칸 | 뜻 |
|---|---|
| `enabled` | 거짓이거나 없으면 포스트백 404, 목록에서 빠진다 |
| `title`, `launch_url` | 앱·웹이 띄울 이름과 주소(`https://` 만). `{user_key}` 를 서버가 회원 식별자로 채운다. 둘 중 하나가 없으면 목록에서 빠진다(포스트백은 받는다) |
| `user_param`, `txn_param`, `reward_param`, `sign_param` | 포스트백에서 회원·거래·보상·서명을 담는 파라미터 이름 |
| `sign_fields` | 서명에 쓰는 파라미터를 순서대로 |
| `sign_algo` | `md5`, `sha256`, `hmac-sha256` 중 하나. 기본값 없음 |
| `allowed_ips` | 네트워크 서버 IP·CIDR. 비우면 보지 않는다 |
| `max_reward` | 한 번에 줄 수 있는 최대 크레딧. 넘으면 400 |
| `ok_body`, `dup_body` | 지급했을 때·이미 지급한 거래일 때 돌려줄 본문(200). 네트워크가 정한 문자열 |
| `test_member_ids` | (선택) 회원 번호 배열. 비어 있지 않으면 이 회원에게만 충전소 목록이 보이고 지급도 이 회원만 받는다. dev 가 실서버라 처음 켤 때는 테스터 번호만 넣고 확인한 뒤 비운다 |

**서명 공식은 잠정이다.** 지금은 `sign_fields` 의 받은 값을 순서대로 이어 붙여
`md5|sha256(값1+값2+…+시크릿)` 또는 `HMAC-SHA256(시크릿, 값1+값2+…)` 의 16진 문자열과 대소문자 없이 비교한다.
네트워크 사양(구분자·시크릿 위치·인코딩)이 다르면 `offerwall._signature` 를 그 사양에 맞춰 고친다.

**회원 식별자는 회원 번호다.** `{user_key}` 에 회원 번호가 들어가 네트워크에 넘어간다. 남의 번호로 바꾼
포스트백은 서명이 없으면 지급되지 않는다.

## 3. 네트워크에 포스트백 주소를 등록한다

```
https://dev.dokilabs.com/api/v1/offerwall/<공급자 키>/postback?user_id={user_id}&transaction_id={transaction_id}&reward={reward}&sign={sign}
```

`{…}` 자리는 네트워크의 치환 문법으로 바꾼다. 파라미터 이름은 2 의 `*_param` 과 같아야 한다. GET 쿼리,
POST 폼(`application/x-www-form-urlencoded`), POST JSON 을 모두 받는다(같은 이름이면 본문이 이긴다).
dev 서버가 실유저 서버다 — 설정을 켜는 순간 실유저에게 열린다.

허용 IP 는 서버가 본 클라이언트 주소로 대조한다. ALB 뒤에서는 uvicorn 이 `SERVER_FORWARDED_ALLOW_IPS` 가
믿는 프록시의 `X-Forwarded-For` 만 반영한다. 네트워크 IP 로 보이지 않으면 그 설정부터 본다.

## 응답

| 경우 | 응답 |
|---|---|
| 지급 | 200 `ok_body` |
| 같은 거래를 이미 지급 | 200 `dup_body`(다시 주지 않는다) |
| 모르는·꺼진 공급자 | 404 `OFFERWALL_PROVIDER_NOT_FOUND` |
| 허용 IP 밖 | 403 `OFFERWALL_IP_NOT_ALLOWED` |
| 서명 없음·틀림 | 403 `OFFERWALL_SIGNATURE_INVALID` |
| 거래 id 없음(64자 초과 포함) | 400 `OFFERWALL_BAD_POSTBACK` |
| 모르는 회원·게스트 | 400 `OFFERWALL_USER_UNKNOWN` |
| 보상 1 미만·정수 아님·`max_reward` 초과 | 400 `OFFERWALL_REWARD_OUT_OF_RANGE` |
| 시크릿 없음 | 503 `OFFERWALL_NOT_CONFIGURED` |

400 세 가지는 `unprocessed_callback`(`source='offerwall'`, `external_id='<공급자>:<거래>'`)에 남는다. 회원 문의가
오면 여기서 찾는다. 지급 기록은 `offerwall_reward` 와 `credit_history`(`reference_type='offerwall'`).

## 앱·웹이 띄울 목록

`GET /api/v1/offerwall/providers`(회원 토큰) → `[{"provider", "title", "url"}]`. 켜졌고 `title`·`launch_url` 이
있는 공급자만 나온다. 기본·게스트는 `[]`, 토큰 없음은 401.

## 끄기

해당 공급자의 `enabled` 를 `false` 로 둔다. 이미 준 크레딧은 회수하지 않는다.

## TNK 설정 예시 (2026-11-06 매체 등록, 앱 ID 1055876)

TNK 공식 가이드(github.com/tnkfactory/android-sdk-rwd, "마. Callback URL")의 콜백은 HTTP POST 폼이고
`md_chk = MD5(app_key + md_user_nm + seq_id)` 다. 시크릿(`OFFERWALL_SECRET_TNK`)은 TNK 콘솔의 App Key 다.
200 이 아니면 TNK 가 5분·1시간 단위로 최대 24시간 다시 보낸다(같은 `seq_id` 는 지급하지 않고 200).
앱 충전소는 웹 주소가 아니라 TNK SDK 로 띄우므로 `launch_url` 은 앱이 "tnk" 공급자를 알아보는 자리표시다.

```json
{"tnk": {"enabled": true, "title": "무료 충전소", "launch_url": "https://www.tnkfactory.com/?user={user_key}",
 "user_param": "md_user_nm", "txn_param": "seq_id", "reward_param": "pay_pnt", "sign_param": "md_chk",
 "sign_fields": ["md_user_nm", "seq_id"], "sign_algo": "md5", "secret_position": "prefix",
 "max_reward": 5000, "ok_body": "OK", "dup_body": "OK", "test_member_ids": [<테스터 회원 번호>]}}
```
