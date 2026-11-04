# Google Play Monthly Subscriptions

## Rollout State

구현과 CI 검증을 마쳤으며 운영 적용을 준비하고 있다. `SUBSCRIPTION_ALLOWANCE_ENABLED=false`가 기본이고 카탈로그 프로비저닝 시 모든 `subscription_plan.sales_enabled=false`로 만든다. 마이그레이션은 빈 테이블만 추가한다. 구독 판매 준비가 끝나기 전 두 스위치를 켜지 않는다. `SUBSCRIPTION_ALLOWANCE_ENABLED`는 새 판매 입구(`catalog`·`prepare`)만 연다. 이미 결제된 구독의 처리(`verify`·`me`·RTDN 갱신·환불·대조 워커·일일 혜택·크레딧 동의)는 이 스위치와 상관없이 늘 동작한다. 그래서 스위치를 내려도 환불은 회수되고, 구독했던 회원에게 동의 없이 크레딧을 받지 않는다. 상품별 신규 판매 중단은 `sales_enabled`로 한다.

## Catalog

| Product | Base plan | KR reference/month | Daily texts | Daily call seconds | Monthly wallet credits |
|---|---|---:|---:|---:|---:|
| ping_daily | monthly | 5900 | 10 | 180 | 300 |
| ping_plus | monthly | 9900 | 25 | 300 | 600 |
| ping_premium | monthly | 19900 | 60 | 600 | 1500 |

원화는 기획 기준이다. 판매 통화·최종 금액은 Play의 현지 가격으로 표시하고 주문 조회의 실제 결제금액을 원장에 저장한다. 기존 충전 API에는 구독용 0원 패키지가 노출되지 않는다. 비교 절약률은 30일간 모든 혜택을 쓴 경우의 크레딧 환산값을 현재 일반 충전 상품의 보너스 포함 최저 단가와 비교한다. 일부 가격을 조회하지 못하면 비교 배지를 숨긴다. 300크레딧을 6000크레딧 지급처럼 표시하지 않는다.

### Play Console Draft Prices

2026-11-04 콘솔에서 세 상품의 `monthly` 기본 요금제 저장을 확인했다. 활성 기본 요금제는 각 0개이며 판매는 시작하지 않았다. 175개 국가/지역을 대상으로 현지 가격을 설정했고, 인도는 아래 금액으로 별도 조정했다. 아래는 저장 당시 주요 국가 가격이며 런타임 가격의 정본은 Google Play다.

| Country / currency | Daily | Plus | Premium |
|---|---:|---:|---:|
| KR / KRW | 5,900 | 9,900 | 19,900 |
| US / USD | 4.39 | 7.49 | 14.99 |
| JP / JPY | 760 | 1,280 | 2,580 |
| SG / SGD | 5.99 | 9.99 | 20.98 |
| HK / HKD | 34.90 | 58.00 | 118.00 |
| IN / INR | 119.00 | 199.00 | 399.00 |

## Catalog Provisioning

`deploy/roles.yaml`의 `subscription-catalog` 작업이 기존 콘텐츠 시드 적재가 끝난 뒤 비판매 카탈로그를 만든다. 수동 점검 시에는 `python -m scripts.seed_subscription_catalog`로 추가 계획을 확인하고, `--execute`로 세 구독 상품과 전용 크레딧 패키지를 한 트랜잭션에서 만든다. 기존 일반 패키지·회원 잔액·판매 스위치는 수정하지 않는다. 다시 실행하면 같은 상품은 유지하며, 기존 상품의 혜택 또는 패키지가 예상과 다르면 변경 없이 중단한다. 구독이 구성된 운영 DB에 콘텐츠 시드 `--replace`를 실행하지 않는다. 기존 FK는 참조 상품 삭제를 계속 차단한다.

## APIs

- `GET /api/v1/subscriptions/catalog`: 판매 허용 상품·문자/통화 단가. 판매 입구 스위치 off일 때 빈 목록.
- `GET /api/v1/subscriptions/me`: 현재 이용권·오늘 잔여량·자동갱신 여부. 스위치와 상관없이 응답한다.
- `POST /api/v1/subscriptions/google/prepare`: 판매 입구 스위치 off일 때 404. 정회원·판매 상태·기존 활성 구독을 검사한다. 최신 유효 `subscription_terms` 문서 ID를 받아 구매 전 동의 이력을 저장하고 Google용 해시 계정 식별자를 준비한다.
- `POST /api/v1/subscriptions/google/verify`: 앱이 보낸 구매 토큰을 Google에 직접 조회한다. 클라이언트의 가격·이용기간·상품 정보를 신뢰하지 않는다.
- 기존 `/payments/iap/google/rtdn`에서 구독 알림과 전체 환불을 별도로 처리한다. 단품 consume/환불 경로는 유지한다.

## Ledger and Failure Handling

`SubscriptionAccount`는 구매창 전에 생성하므로 결제 직후 앱이 종료돼도 RTDN으로 계정을 연결할 수 있다. Google의 계정 해시가 맞지 않으면 타 회원·재가입 계정에 구매를 이전하지 않는다. 토큰 원문은 재검증에 필요하여 전용 거래 표에 저장하며 응답·로그에 노출하지 않는다.

월별 성공 주문 해시를 `subscription_period` PK로 사용한다. 동일 토큰의 새 갱신 주문은 새 지급이고 같은 주문 재전송은 중복 지급하지 않는다. 지급과 기간 원장을 커밋한 후 서버에서 acknowledge한다. 실패하면 앱·RTDN이 재시도하며 SUBS는 consume하지 않는다.

앱 검증과 RTDN이 동시에 acknowledge하거나 성공 응답이 유실되면 Google의 `acknowledgementState`를 다시 조회한다. `ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED`가 확인된 경우에만 성공으로 복구한다. 미확인 상태의 409·429·일시적 서버/통신 오류는 1회 더 시도하며, 전체 복구는 기본 20초로 제한한다. 끝내 확인되지 않으면 기존 재시도 가능한 502를 유지한다. 지급 원장이나 실제 월 갱신 주기는 바꾸지 않는다. 오류 진단에는 작업명·HTTP 상태만 남기고 구매 토큰·응답 본문은 남기지 않는다.

ACTIVE·GRACE·CANCELED이면서 아직 만료되지 않은 기간만 일일 혜택을 제공한다. 일반 취소는 결제 기간까지 유지한다. HOLD·PAUSED·EXPIRED는 중단한다. 교체된 토큰은 다시 활성화하지 않는다. 환불은 주문 단위로 그 결제의 남은 lot만 회수하며 다른 결제 잔액을 침범하지 않는다. 지급 전 환불 알림은 tombstone으로 남겨 추후 잘못 지급하지 않는다.

주요 잠금 순서는 회원 → 거래 당사자 → 이용권 → 지갑이다. 통화 쪽은 통화 → 이용권 → 지갑 순서다. Google HTTP 호출 중 DB 트랜잭션을 유지하지 않는다. 운영과 분리된 PostgreSQL에서 기존 테이블에 구독 마이그레이션 178·179를 적용하고 기존 잔액 불변, 동시 최초 구매/갱신/환불 및 일일 문자 한도를 검증했다. 스토어 HTTP 응답은 대역이므로 실제 Play 결제 검증을 대신하지 않는다.

## Plan Change

구독 중에는 상위 플랜으로 바꾸는 것만 연다(2026-11-04). 상위 플랜은 매일 통화·문자가 모두 줄지 않고 하나라도 느는 플랜이다(`routes/subscriptions.is_upgrade`). `prepare` 가 `change: "upgrade"` 를 돌려주면 앱은 Google Play 교체 결제(`SubscriptionUpdateParams`, 즉시·전액 결제 `CHARGE_FULL_PRICE`)로 새 토큰을 받는다. `verify` 는 새 토큰의 `linkedPurchaseToken` 으로 옛 토큰을 superseded 로 돌리고, 새 주문에 새 플랜의 월 크레딧을 지급하며, 일일 혜택을 새 플랜으로 바꾼다. 결제일은 변경한 날로 다시 시작한다.

하위 플랜·같은 플랜은 `SUBSCRIPTION_ALREADY_ACTIVE` 로 막는다. 다음 결제일 교체(deferred)는 새 토큰의 주문 대조가 실결제로 검증되지 않아 열지 않았다. 하위 플랜을 원하면 해지 후 만료되고 다시 구독한다.

## Daily Usage

한국시간 자정 초기화, 이월 없음. 통화 슬롯은 최대 60초이며 자정·구독 만료를 넘지 않는다. 슬롯은 시작 때 예약되므로 일찍 종료한 초 단위 차액은 자동 복구하지 않는다. 이미 예약한 슬롯은 재시도로 중복 차감하지 않는다. 무료분 뒤에는 `CALL_CREDIT_CONSENT_REQUIRED`와 현재 `per_minute`를 반환한다. 사용자가 그 가격을 승인한 해당 통화만 크레딧을 사용한다. 가격이 바뀌면 `PRICE_CHANGED`로 다시 동의받는다.

문자 메시지는 일일 한도를 먼저 사용하며 답 생성 실패 시 같은 키의 예약을 한 번만 복구한다. 스테이지 도전·유료 미디어는 이 혜택에 포함하지 않는다. 구버전 앱과 비구독자는 기존 과금을 유지한다. 구독 계정이 구버전 앱을 사용하면 무료분 이후 동의 UI가 없으므로 계속 통화할 수 없으며 동의 없는 크레딧 차감은 하지 않는다.

## Reconciliation and Limits

역할이 `combined`·`control` 인 프로세스(`API_PROCESS_ROLE`)에서 판매 입구 스위치와 상관없이 돌며 백그라운드 DB 예산을 사용한다. 기본 역할 `combined` 인 api 태스크마다 하나씩 돈다. 6시간 이상 재확인하지 않은 구독 중 만료 후 60일 이내 토큰을 한 번에 최대 50개, 건별 1초 간격으로 처리하고 배치 사이 60초 쉬며 키셋 순회한다. 한 토큰의 오류가 후속 토큰을 막지 않는다. 갱신·환불 RTDN이 주 경로이며 이 작업은 누락 복구용이다. 다중 프로세스가 같은 주문을 조회해도 지급 원장은 멱등이어야 한다. 같은 작업이 1시간마다 Google 환불 목록(`voidedpurchases.list`, 단품·구독, 최근 29일)을 읽어 우리가 아는 구독 토큰의 주문을 RTDN 환불과 같은 규칙으로 회수한다. 교체된 토큰·만료 60일이 지난 토큰의 주문도 대상이다. 이미 회수한 주문은 다시 깎지 않는다. 서비스 계정에 Play Console 재무 데이터 보기 권한이 필요하다.

재조회는 Google 최신 주문만 보므로 여러 달의 전체 누락 거래(지급)는 복원하지 못한다. 과거 월의 전체 환불은 환불 목록으로 최근 29일 안의 것만 회수한다. 29일 넘는 장기 장애와 과거 주문 부분환불은 처리하지 않는다. 이 예외 처리와 운영 경보·실제 스토어 테스트가 끝나기 전 판매하지 않는다.

## Launch Gates

- 테스트 전용 PostgreSQL에서 177→179 마이그레이션, 기존 잔액 불변, 동시 검증/갱신/환불 경합 확인.
- Android 작은 화면·키보드·화면 회전, 구매 중 앱 종료, 재로그인·다른 계정 복원, 무료분 소진 동의 UI 확인.
- Play 라이선스 테스터로 실제 신규 결제·ack·갱신·취소·유예·보류·전체 환불 확인. 현재 단위 테스트는 Google API 대역을 사용한다.
- Play 각 국가 상품 가격·기본 요금제 저장 및 인앱 가격 표시 확인. 초안 생성만으로 판매가 켜진 것이 아니다.
- `data/seed/terms/subscription_terms*.v1.md`의 한국어·영어·일본어·힌디어·스페인어 구독 전용 문서는 배포 seed로 게시한다. 초안의 시행일을 확정하고 일반 충전 약관과의 우선 적용 범위를 명시했다. 구매 약관 ID·동의 시각 저장 및 탈퇴 시 별도 구독 취소 안내는 구현되어 있다. 필수 가입 약관 버전은 바꾸지 않는다.
- 운영 DB 스냅샷·마이그레이션 계획 확인 → 기능 off로 서버 배포 → 내부 테스트 앱 → 제한된 테스트 → 판매 활성화.
- 기록이 생긴 후 스키마 downgrade는 거부한다. 장애 시 기록을 보존하고 코드 수정/판매 중단으로 대응한다.
