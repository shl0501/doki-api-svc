# 2026-10-07 해외 접속자 무료

## 무엇을 바꿨나

해외(KR 아님) 접속자는 크레딧이 드는 모든 것을 무료로 쓴다 — api-svc `50d296c`(브랜치
`feat/overseas-free`, 인앱결제 PR #86 위), 웹 frontend `cda4a5d`(`feat/web-overseas-free`, PR #87).

## 왜

- 초반 마케팅. 해외는 유료 숏츠·갤러리·특별행동·사진·상품을 크레딧 없이 쓴다. 한국은 그대로 유료.
- 관계 조건(여자친구 단계)·성인 게이트(국내 본인인증 / 해외 자기 신고)는 그대로다. 무료는 크레딧·가격뿐.
- **기록을 남기지 않는다.** 구매·쇼츠 권한·특별행동 소장·사진 해금 행을 만들지 않는다. 읽는 쪽이
  "권한 있음"으로 볼 뿐이라 스위치를 끄면(또는 KR 에서 접속하면) 다시 잠긴다. 무료 기간에 본 것을
  영구 소장으로 남기면 유료 전환 때 되돌릴 방법이 없다.
- 판정은 `app/services/pricing.py` 의 `viewer_pays_nothing()` 한 곳. 접속 국가는 이미 있던
  `current_viewer_region()`(CloudFront 비밀 헤더가 맞을 때만 해외)을 쓴다.
- 통화(콜) 크레딧 비용은 서버 코드에 없다(통화는 크레딧을 쓰지 않는다). 웹이 원격 설정으로 그리던
  통화 비용 표시만 감췄다.

## 지금 진행 중인 것

- 서버 PR 은 **#86(인앱결제) 머지 후 머지**한다. 브랜치가 #86 위에서 시작했다. #86 이 main 에
  들어가면 `git merge origin/main` 으로 따라잡는다(force-push 금지라 rebase 하지 않는다).
- 마이그레이션 head 는 `121_overseas_free`(down `120_store_in_app_purchase`). 다른 세션이 121 을
  또 만들면 head 가 갈라진다 — 번호를 확인하고 다음 번호를 쓴다.
- 운영 DB 에는 아직 적용하지 않았다. 배포하면 migration 121 이 스위치를 **켠 채로** 넣는다.

## 다음 세션이 알아야 할 것

- **끄는 법**(배포 없이, 설정 캐시 30초 뒤 반영):

      UPDATE app_config SET value = 'false' WHERE key = 'pricing.overseas_free';

  끄면 해외도 다시 유료이고, 무료로 열렸던 콘텐츠는 다시 잠긴다(기록이 없으므로).
- **VPN 으로 한국 사용자가 무료가 될 수 있다.** CloudFront 가 보는 접속 국가를 믿기 때문이다.
  헤더 위조(ALB 직통)는 비밀 헤더 확인으로 막히지만 VPN 은 못 막는다. 수용한 위험이다.
- `CLOUDFRONT_ORIGIN_SECRET` 이 비어 있으면 모두 KR 로 판정돼 아무도 무료가 아니다(fail closed).
  켰는데 해외가 여전히 유료면 컨테이너에서 `printenv CLOUDFRONT_ORIGIN_SECRET` 부터 본다.
- 행이 없거나 값이 틀리면 유료로 본다(코드가 공짜를 정하지 않는다).
- 테스트 시드(`tests/app_settings_seed.py`)는 이 스위치를 **false** 로 둔다 — 해외 PayPal·자기 신고
  테스트가 해외 요청으로 결제 경로를 보기 때문이다. `tests/routes/test_overseas_free.py` 가 켜고 본다.
- 응답 변화: `ProductPurchaseResponse.purchase_id`·`SpecialClipPurchaseResponse.entitlement_id` 가
  무료일 때 0("기록 없는 무료"). null 이 아닌 이유: iOS `CallActionAPI.swift` 가 비선택 Int 로 디코딩한다. 상품 구매는 `status="free"`. `GET /credits/packages`·특가 목록에 `free_access`.
- 숏츠 피드는 원래 여자친구 조건이 없다(구매만 봤다). 그래서 해외 무료면 쌍둥이 유료 숏츠는
  관계와 상관없이 피드에서 열린다. 갤러리 "너에게만" 탭과 MY 좋아요 갤러리는 여자친구 단계를 그대로 본다.
- 비로그인 해외 접속자도 무료 판정을 받는다(목록 잠금이 풀린다). 구매 라우트는 원래 로그인이 필요하다.
- 백엔드 PayPal·인앱결제 라우트는 막지 않았다. 웹은 진입점을 감추지만, 요청을 직접 보내면 결제는 된다.
