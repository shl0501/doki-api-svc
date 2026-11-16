---
schema_version: "llmwiki-1.0"
id: "ADR-0026"
type: "decision"
title: "Environment Settings versus Database Policy Settings"
description: "Deployment-varying values stay in environment settings with fail-closed defaults; product policy that changes without a deploy lives in app_config rows with a public flag and no code defaults"
status: "draft"
owners:
  - "TBD"
tags:
  - "config"
  - "app-config"
  - "settings"
applies_to:
  - "app/config.py"
  - "app/services/auth/jwt_tokens.py"
  - "app/services/auth/kakao_auth.py"
  - "app/services/app_settings.py"
  - "app/models/system/app_config.py"
  - "app/api/routes/system.py"
  - "alembic/versions/099_app_config_settings_store.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-11-16-legacy-ui-content-access.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-29-app-settings-store.md"
related_docs:
  - "ADR-0022-credit-commerce.md"
  - "ADR-0021-portone-payment-integration.md"
  - "../raw/2026-09-29-app-settings-store.md"
verification: "corroborated"
created_at: "2026-09-29"
updated_at: "2026-11-16"
---
# Context

설정으로 다뤄야 할 값이 코드 상수, 환경변수, DB 세 곳에 기준 없이 흩어져 있었다. 게스트 한도와 최소 클립 수는 코드 상수였고, 사진 쿨다운과 감출 캐릭터 목록은 운영자가 바꾸려는 정책인데 환경변수였다. 환경변수는 프로세스가 뜰 때 한 번 읽히므로 재기동 없이는 바뀌지 않는다.

`GET /api/v1/app/config` 는 인증 없이 `app_config` 표 전체를 돌려주고 있었다. 행이 가격 하나뿐일 때는 드러나지 않았지만, 정책 값을 이 표로 옮기면 전부 공개된다.

`DEBUG` 의 기본값은 true 였다. 배포 env 에서 이 키가 빠지면 운영 검증을 건너뛰고 개발 라우트와 개발 회원 폴백이 함께 열렸다.

# Decision

## 두 저장소의 경계

| 저장소 | 담는 것 | 바꾸는 방법 |
|---|---|---|
| 환경 설정(`app/config.py`) | 환경마다 달라지는 값: 주소, 자격, 타임아웃, 풀 크기, 단계적 전환 플래그 | env 를 고치고 재기동 |
| DB 정책 설정(`app_config`) | 배포 없이 바꾸는 제품 정책: 한도, 가격, 노출 목록, 기간 | 행을 고치면 30초 안에 반영 |

프로토콜 상수와 다른 서비스와의 계약 값은 둘 다 아니며 코드에 둔다. 메시지 길이 제한이 그렇다. 한쪽만 바꾸면 깨지는 값은 설정이 되면 안 된다.

## 환경 설정은 닫힌 쪽으로 떨어진다

- `DEBUG` 의 기본값은 false 다. 로컬은 `.env` 에 true 를 적는다.
- `APP_ENV` 는 `local`, `dev`, `prod` 중 하나다. CDN 주소 같은 값으로 환경을 짐작하지 않는다.
- 운영에서 `AWS_S3_BUCKET` 이 있는데 `CDN_BASE_URL` 이 비면 부팅을 거절한다.
- 소셜 로그인 대상(`GOOGLE_IOS_CLIENT_ID`, `APPLE_BUNDLE_ID`)은 코드 기본값이 없다. 비어 있으면 그 로그인 수단은 전부 거절된다.
- `.env.example` 의 키 집합은 `Settings` 의 필드 집합과 같아야 한다. `tests/test_env_example_contract.py` 가 고정한다.
- 운영에서 `KAKAO_REST_API_KEY` 가 있는데 `KAKAO_ALLOWED_REDIRECT_URIS` 가 비면 부팅을 거절한다. 웹 카카오 로그인은 클라이언트가 보낸 `redirect_uri` 를 이 목록과 대조한 뒤에만 카카오에 넘긴다.
- `APPLE_BUNDLE_ID` 는 쉼표로 여럿 적는다. 앱 번들 id 와 웹 Services ID 가 다르기 때문이다.
- 토큰의 `iss` 는 `JWT_ISSUER` 다. 앱 이름과 분리했으므로 이름을 바꿔도 토큰은 유효하다.
- `/internal/capacity` 는 `INTERNAL_OPS_TOKEN` 이 있으면 그 값만 받는다. 비어 있으면 예전처럼 chat-svc 토큰을 받는다.

## 값이 서로 묶인 환경 설정

설정으로 뺀 값 가운데 몇은 다른 값과 부등식으로 묶여 있다. 부팅 검증이 고정한다.

| 조건 | 어기면 생기는 일 |
|---|---|
| refresh 수명 > access 수명 | access 가 만료됐을 때 되살릴 refresh 가 이미 죽어 있다 |
| 메일 시도 횟수 × (연결 + 읽기 상한) < `PAYMENT_WORKER_LEASE_SECONDS` | lease 가 먼저 풀려 다른 worker 가 같은 메일을 겹쳐 보낸다 |
| keepalive 연결 수 ≤ 전체 연결 수(chat REST, PortOne) | 풀 설정이 성립하지 않는다 |
| 결제 backoff base ≤ max | 첫 재시도부터 상한에 걸린다 |

`CHAT_STREAM_IDLE_READ_TIMEOUT_SECONDS` 는 기본이 비어 있다(끝없이 기다린다). chat-svc 가 10초마다 keepalive 를 보내므로 채운다면 그보다 넉넉히 길게 둔다. 모든 스트림 구간에서 keepalive 가 끊기지 않는지는 아직 확인하지 않았으므로 기본값을 바꾸지 않았다.

## DB 정책 설정

- 키마다 타입과 허용 범위는 `app/services/app_settings.py` 가 선언한다. 표에는 값, 공개 여부, 설명, 수정 시각만 둔다.
- **코드 기본값을 두지 않는다.** 행이 없거나 값이 범위를 벗어나면 읽는 쪽이 실패한다. 정책 값이 코드와 DB 두 곳에 있으면 어느 쪽이 맞는지 알 수 없고, 행이 사라진 것을 아무도 모른 채 코드 값으로 계속 돌게 된다.
- 행은 migration 이 넣는다. 이미 있는 행은 덮어쓰지 않는다.
- `GET /api/v1/app/config` 는 `is_public` 이 참인 행만 돌려준다. 기본은 비공개다.
- 읽는 길은 둘이다. `get` 은 프로세스 메모리에 30초 담아 둔 값을 준다. `read_in_transaction` 은 지금 트랜잭션에서 직접 읽는다. 가격과 보너스 크레딧 만료일처럼 돈이 움직이는 자리는 뒤쪽을 쓴다.

## 키

| 키 | 공개 | 뜻 |
|---|---|---|
| `android.content_identity_verification_required` | 공개 | 안드로이드 콘텐츠 본인인증 요구. false면 미인증·익명도 콘텐츠를 연다. 웹·iOS와 구매·지역·확인된 미성년 제한은 유지한다. migration 196이 false로 넣는다 |
| `android.content_cohorts_enabled` | 비공개 | 안드로이드 요청에 신규·기존 콘텐츠 분기를 적용한다. migration 196이 false로 넣는다. 웹·iOS 분기와 미리보기·파일럿 제한은 유지한다 |
| `price.call_action_cost` | 공개 | 특별행동 영상 한 편의 크레딧 가격 |
| `guest.call_limit` | 공개 | 게스트가 걸 수 있는 통화 수. 서버가 센다 |
| `guest.shorts_limit` | 공개 | 게스트가 볼 수 있는 쇼츠 수. 앱이 센다 |
| `stage.min_clips` | 비공개 | 라이브 클립이 이 편수 미만인 단계는 통화할 수 없다 |
| `photo.cooldown_turns` | 비공개 | 사진과 사진 사이에 쌓여야 하는 텍스트 턴 수 |
| `character.hidden_ids` | 비공개 | 목록·탐색·검색에서 감출 캐릭터. 상세 조회와 통화는 막지 않는다 |
| `content.segments` | 비공개 | 회원 무리별 노출(JSON). 캐릭터·쇼츠마다 `preview`(미리보기 회원만)·`new`(`new_member_since` 이후 가입자만)·`existing`(그 전 가입자만)을 정한다. 목록·탐색·검색·쇼츠 피드에서만 빼고 상세 조회·통화·산 편 재생은 막지 않는다. 로그인 전 요청과 `new_member_ids` 회원은 신규로 본다. migration 193 이 `{}` 로 넣는다(`services.content_segments`) |
| `credit.bonus_expire_days` | 비공개 | 충전 보너스 크레딧의 유효기간. 0 이면 무기한 |
| `credit.paid_expire_months` | 공개 | 결제로 충전한 유상 크레딧의 유효기간(개월). 결제 시점부터 달력으로 센다. 0 이면 무기한. migration 103 이 12 로 넣는다 |
| `payment.self_cancel_days` | 공개 | 결제 승인 뒤 회원이 직접 취소할 수 있는 기간 |
| `payment.overseas.country_currency` | 비공개 | 해외 접속 국가별 PayPal 결제 통화(JSON). `"*"` 는 표에 없는 나라. KR 은 적지 않는다. migration 118 |
| `payment.overseas.prices` | 비공개 | 해외 상품별 현지 가격(JSON, 금액은 `"0.99"` 같은 문자열). 서버가 최소 단위 정수로 바꾼다. 가격이 없는 상품은 해외에서 팔지 않는다. migration 118 |
| `payment.billing.allowed_countries` | 비공개 | 빌링키(저장한 카드) 등록·결제를 여는 접속 국가(쉼표 구분). 없는 나라는 503 `PAYMENT_METHOD_UNAVAILABLE`. 빈 값·행 없음이면 아무 데서도 열지 않는다. migration 181 이 `KR` 로 넣는다 |
| `offerwall.providers` | 비공개 | 오퍼월 공급자별 포스트백 설정(JSON: 켜기·파라미터 이름·서명 방식·허용 IP·보상 상한·띄울 주소). 서명 시크릿은 담지 않는다 — 환경 설정 `OFFERWALL_SECRET_<키 대문자>`. migration 183 이 `{}`(모두 꺼짐)로 넣는다 |

# Behavior Changes

- 2026-11-16 최종 범위는 안드로이드만이다. migration 195의 공통 설정 변경은 196이
  `ops.195_legacy_ui_backup`에서 복구한다(`content.segments`, 공통 인증 설정, 인기순위).
  안드로이드 홈·새 쇼츠·바로 재생·인증 진입점은 끄고 세 화면 테스터 목록을 비운다.
  안드로이드 전용 설정으로 본인인증 요구와 신규·기존 분기만 끈다.
  196의 이전 값도 비공개 `ops.196_android_only_backup`에 보관한다. 두 downgrade는 이후 운영 변경을 덮지 않는다.

- 결제 자가 취소는 승인 시각부터 `payment.self_cancel_days` 일 안에서만 된다. 지나면 `409 SELF_CANCEL_WINDOW_EXPIRED` 이고 관리자 취소는 영향이 없다. 크레딧을 쓰지 않았어야 한다는 기존 조건은 그대로다.
- 특별행동 가격 행이 없으면 구매는 `409 SPECIAL_CLIP_PRICE_UNAVAILABLE` 로 거절된다. 예전에는 코드가 10 을 대신 넣었다.
- 탐색 피드는 `character.is_active` 가 거짓인 캐릭터를 내보내지 않는다.
- 개발용 판단 로그 수집기는 `DEBUG` 일 때만 붙는다.

# Storage and Rollout

`099_app_config_settings_store` 는 `098_item_audience_rating` 다음이다. 컬럼 셋을 더하고 가격 행을 공개로 표시한 뒤 새 행 일곱을 넣는다.

환경변수였던 `PHOTO_COOLDOWN_TURNS`, `HIDDEN_CHARACTER_IDS`, `CREDIT_BONUS_EXPIRE_DAYS` 는 migration 이 실행 시점의 환경변수 값을 먼저 읽어 옮긴다. 없을 때만 예전 코드 기본값을 넣는다. 그래서 **배포 env 에서 이 세 키를 지우는 것은 migration 이 돈 뒤여야 한다.**

배포 전에 env 에 있어야 하는 키는 `GOOGLE_IOS_CLIENT_ID`, `APPLE_BUNDLE_ID`, `APP_ENV`, 그리고 카카오 웹 로그인을 쓰는 환경의 `KAKAO_ALLOWED_REDIRECT_URIS` 다. `APP_ENV` 는 환경마다 값이 달라 `deploy/roles.yaml` 에 고정하지 못한다. 인프라가 게시하는 사실에 환경 이름이 없기 때문이다.

downgrade 는 새 행과 컬럼을 지운다. 운영자가 고친 값은 함께 사라진다.

# Change Guidance

- 새 정책 값을 더할 때는 `app_settings.py` 에 키를 선언하고 migration 으로 행을 넣는다. 테스트가 쓰는 행은 `tests/app_settings_seed.py` 에 더한다. 선언과 seed 가 어긋나면 `tests/services/test_app_settings.py` 가 실패한다.
- 앱에 내려줄 값이 아니면 공개로 표시하지 않는다.
- 돈이 움직이는 자리에서 `get` 을 쓰지 않는다.
- 환경 설정을 더하거나 지우면 `.env.example` 도 함께 고친다.

# Verification

정책 값의 타입 검사, 행 누락 시 실패, 담아 둔 값의 재조회, 트랜잭션 직접 읽기를 단위 테스트로 본다. 공개 범위는 비공개 행이 응답에 없는지로 본다. 게스트 한도·자가 취소 기간·보너스 만료일·감출 캐릭터는 행을 바꿨을 때 동작이 따라오는지 본다. migration 은 disposable PostgreSQL 에서 기본값 삽입, 환경변수 값 이관, downgrade 를 검증한다.

# Amendments

## 2026-11-04 — 설정이 없거나 틀리면 그 값에 기대는 일만 닫는다 (draft, X11)

[ADR-0035](ADR-0035-api-svc-layering-and-usecase-rules.md) X11 의 방향이다. X11 축 PR 이 코드와 함께 반영할 때까지 목표 규칙이며, 그 전까지는 위 본문이 지금 동작이다.

- 「DB 정책 설정」의 「행이 없거나 값이 범위를 벗어나면 읽는 쪽이 실패한다」를 바꾼다. 설정이 없거나 틀리면 그 값에 기대는 일만 닫는다.
- 키는 `ALL_SETTINGS` 선언·마이그레이션 적재·테스트 대조를 거친다. 환경 값은 진입점이 주입한다.
- 「두 저장소의 경계」의 단계적 전환 플래그: 플래그 갈래는 하나만 남기고, 전환이 끝나면 플래그와 옛 갈래를 지운다. 은퇴 키 행은 지우지 않거나 축소 단계에서 지운다.
