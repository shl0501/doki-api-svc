# 2026-10-07 해외 접속자 성인 콘텐츠 자기 신고 게이트

## 무엇을 바꿨나

해외(KR 아님) 웹 접속자가 "18세 이상입니까?" 자기 신고로 성인 콘텐츠를 보게 하고, 국가·미국 주 단위
차단 목록을 원격 설정으로 둔다. 서버 브랜치 `feat/overseas-adult-self-declare`(api-svc), 웹 브랜치
`feat/web-overseas-adult-gate`(frontend WEB/). 커밋 해시는 각 PR 참고.

- 접속 지역: `app/services/viewer_region.py` — CloudFront `CloudFront-Viewer-Country`·
  `CloudFront-Viewer-Country-Region` 헤더 → contextvar. 헤더 없으면 KR.
- 판정: `app/services/content_access.py` 의 `_adult_denial` 하나로 모았다. `viewer_is_adult`·
  `viewer_sees_adult`·`require_audience_access`·`audience_lock_reason`·새 `adult_gate` 가 모두 이것을 쓴다.
- 신고: `POST /api/v1/members/me/adult-self-declaration` `{"is_adult": true}` →
  `member.adult_self_declared_at`·`_country`·`_region`(마이그레이션 119).
- 클라이언트 안내: `GET /api/v1/identity/me` 에 `adult_gate`·`viewer_country`, 특별행동 `lock_reason` 에
  `self_declaration_required`·`region_restricted`, 403 코드 `ADULT_SELF_DECLARATION_REQUIRED`·`REGION_RESTRICTED`.
- 원격 설정(비공개): `adult.overseas_self_declare_enabled`=true, `adult.blocked_countries`="",
  `adult.blocked_us_regions`=TX,UT,LA,MS,AR,VA,MT,NC,ID,FL,IN,KY,NE,AL,KS,OK,SC,TN,GA,SD,WY,ND,MO,AZ.

## 왜

- 해외 사용자는 한국 휴대폰 본인인증(KCP)을 받을 수 없어 성인 콘텐츠가 영영 잠겨 있었다.
- **인도·일본을 포함한 해외 자기 신고는 사용자 결정이다. 법률 검토를 권고한다.** 거짓 신고 책임은
  약관에 있다고 가정하고 신고 시각·국가·주를 기록으로 남긴다.
- 미국 주 기본 목록은 성인 사이트 연령확인법 주로 넣었으나 2026-10 최신 목록은 확인하지 못했다 —
  **법률 확인 필요**. 운영 중 `app_config` 행만 고치면 된다(30초 캐시).
- 차단 지역은 본인인증 성인도 막는다(그 지역 법이 요구하는 연령확인 방식을 우리가 충족하는지 모른다).
- 국내 규칙은 그대로다. 국내 경로는 원격 설정을 읽지도 않는다.

## 지금 진행 중인 것

- `feat/overseas-paypal`(PayPal) 브랜치도 접속 국가 판별 헬퍼를 만든다. 둘 다 main 에 들어가면
  `viewer_region.py` 와 합친다.
- 마이그레이션 119 는 PayPal 의 `118_overseas_paypal_pricing` 위에 있다(main 병합 때 118→119 로 옮김). PayPal·인앱결제(`feat/iap-verify`) 브랜치가
  같은 자리에 마이그레이션을 얹으면 head 가 둘이 된다 — 나중에 머지되는 쪽이 down_revision 을 고친다.

## 다음 세션이 알아야 할 것

- ALB 가 공개라 CloudFront 국가 헤더는 위조된다. 그래서 `X-Origin-Verify` 가 `CLOUDFRONT_ORIGIN_SECRET`
  과 같을 때만 국가·주 헤더를 믿고, 아니면 KR(국내 본인인증)로 본다. **비밀을 넣기 전에는 해외 판정이
  꺼져 있다** — 배포 env 와 CloudFront origin custom_header 에 같은 값을 넣어야 해외 게이트가 켜진다.
  규칙·키·`viewer_location(request, settings)` 시그니처는 PayPal PR(#83) `payment/region.py` 와 같다.
- `.env.example`·`app/config.py` 의 `CLOUDFRONT_ORIGIN_SECRET` 은 PayPal PR 에도 같은 줄이 있다 — 머지 때
  중복 키 정리 필요.
- CloudFront 가 원본 요청에 두 헤더를 넘겨야 한다(원본 요청 정책). 안 넘기면 모두 KR 로 보여 지금과 같다.
- 끄는 법: `adult.overseas_self_declare_enabled=false` → 해외도 본인인증만(배포 불필요).
- 되돌리기: 웹 PR 을 먼저 되돌리고 서버를 되돌린다. 서버만 되돌려도 웹은 `adult_gate` 가 없으면
  옛 동작(본인인증)으로 떨어진다. 마이그레이션 119 downgrade 는 신고 기록 칸을 지운다(기록 소실).
- 앱(iOS·Android)은 바뀌지 않는다 — 플랫폼 축(`client_is_web`)이 먼저 막는다.
