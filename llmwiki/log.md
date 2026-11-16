---
schema_version: "llmwiki-1.0"
id: "LOG-LLMWIKI-MAINTENANCE"
type: "log"
title: "LLMWiki Maintenance Log"
description: "Append-only maintenance log for backend2 LLMWiki updates and agent sessions"
status: "current"
source_layer: "wiki"
owners:
  - "TBD"
tags:
  - "llmwiki"
  - "maintenance"
  - "log"
related_docs:
  - "index.md"
  - "policy.md"
  - "llm-entry.md"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-07-09-backend2-reconstruction-and-phase-a.md"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-11-16"
---
# LLMWiki Maintenance Log

## 2026-11-16 — Legacy UI and Content Access Rollback

- 사용자의 후속 지시로 안드로이드만 적용하도록 범위를 좁혔다. 웹 변경을 원복하고 migration 196으로
  공통 설정을 복구하며 안드로이드 전용 인증·신규 회원 분기 설정을 도입했다.

- [사용자 요청](raw/2026-11-16-legacy-ui-content-access.md)을 기록하고 콘텐츠 접근·인증 도메인과 ADR-0026에 합성했다.
  신규·기존 분기와 새 화면을 되돌리고 콘텐츠 본인인증 요구를 별도 정책으로 해제한다.
  관리자·파일럿 노출, 인증 기록, 등급·구매·관계 단계·지역·확인된 미성년 제한을 보존한다.

## 2026-11-13 — Admin Normal Calls

- [사용자 요청](raw/2026-11-13-admin-normal-calls.md)을 기록하고 [ADR-0024](decisions/ADR-0024-resumable-call.md)에 관리자 일반 통화 예외를 합성했다. 관계 단계는 유지하고 통화 챕터만 고정하며, 과거 미션은 기존 포기 경로로 정리한다. 별도 시연 서지안·일론과 일반 회원은 변경하지 않는다.

## 2026-11-05 — Unauthenticated Write Routes List (ADR-0035 X8)

- [ADR-0035](decisions/ADR-0035-api-svc-layering-and-usecase-rules.md) X8 의 경로 목록 자리를 infra `v2/009-edge-protection` 에서 `app/api/route_guards.py` 로 고쳤다. 계약 테스트 `tests/test_route_guard_contract.py` 가 앱 라우트 표와 대조한다(무인증 쓰기 8: 로그인 입구 7 + 사전예약). dev WAF 는 사용자 결정으로 보류(2026-11-04).
- 콜백·내부 4경로(포트원 웹훅·애플 알림·구글 RTDN·chat-svc terminal)의 확인을 의존성으로 옮겼다. [ADR-0021](decisions/ADR-0021-portone-payment-integration.md) Amendment 2026-11-05: 서명을 통과 못 한 포트원 웹훅은 401 이고 행을 남기지 않는다.

## 2026-11-04 — api-svc Layering and Use-case Rules (ADR-0035 draft)

- [사용자 결정 원문](raw/2026-11-04-api-svc-structure-unification.md)을 보존하고 [ADR-0035](decisions/ADR-0035-api-svc-layering-and-usecase-rules.md)(draft)에 R0·X1~X18·잠금 순서·확장·축소 마이그레이션 규칙을 합성했다. X11 은 [ADR-0026](decisions/ADR-0026-app-settings-store.md), X18·X7 커서는 [ADR-0005](decisions/ADR-0005-opaque-cursor.md) 에 draft Amendment 로 적었다. 목표 규칙이라 각 축 PR 이 코드와 함께 반영하고, 마지막 축 PR 때 ADR-0035 를 `current` 로, ADR-0006 을 `superseded` 로 바꾼다.
- 정책상 `current` 인데 코드와 다른 ADR-0001·0002·0004·0005 를 `draft` 로 내렸다.
- 지금 코드와 이미 다른 문장을 지금 사실로 고쳤다: 인증의 「요청 경로 DB 조회 없음」(ADR-0001·0002·auth-domain, 모순 표지 제거), ADR-0004 `total_follower`(017 에서 제거됨), ADR-0023 locale 여섯 쌍, ADR-0026 `credit.paid_expire_months`·`payment.self_cancel_days` 공개, content-access 해외 자기 신고는 만 18세 이상 회원만, CONTRACT-0003 오프닝 해석 레인·prod 텍스트 전용 플래그·`retryable` 문장, CONTRACT-0004 여자친구 단계 disabled·캐릭터 403/404, `docs/api-capacity.md` 오프닝 해석 세 곳.

## 2026-11-04 — Billing Key Re-registration And Allowed Countries

- [ADR-0021](decisions/ADR-0021-portone-payment-integration.md) Amendment 2026-11-04 를 썼다. 빌링키 등록을 `bid` 하나로 찾아 재등록·남의 키·동시 등록의 500 을 없앴다. 빌링 라우트는 `payment.billing.allowed_countries`(migration 181, 기본 `KR`)가 정한 나라에서만 연다. [ADR-0026](decisions/ADR-0026-app-settings-store.md) 설정 표에 그 키를 더했다. 근거는 2026-10-28 구조 점검 F02 에서 내린 사용자 결정이다.

## 2026-11-04 — Monthly Subscription Allowances

- [요청 근거](raw/2026-11-04-monthly-subscriptions.md)를 보존하고 [크레딧 도메인](domains/credit-commerce.md)에 일일 이용권·월별 지급·개별 구매 동의·판매 중단 규칙을 합성했다.
- 구현 및 출시 전 검증 범위는 `docs/subscriptions.md`에 기록했다. 실제 판매·운영 반영은 별도 검증을 거친다.

## 2026-10-31 — Payment Provider Call Columns Rename Steps 2-4

- 사용자 결정을 [raw source](raw/2026-10-31-payment-provider-call-rename.md) 「Steps 2-4 In One Release」에 더하고 [ADR-0021](decisions/ADR-0021-portone-payment-integration.md) Amendment 2026-10-31 에 이어 적었다. migration 162 가 새 칸을 옛 칸 값으로 맞추고 `prepare_*` 네 칸을 지우며, 코드는 `provider_call_*` 만 읽고 쓴다. 배포 중 옛 태스크의 결제 조회 실패 창은 받아들였다.

## 2026-10-31 — Payment Provider Call Columns Rename Step 1

- 사용자 결정을 [raw source](raw/2026-10-31-payment-provider-call-rename.md)에 기록하고 [ADR-0021](decisions/ADR-0021-portone-payment-integration.md) Amendment 2026-10-31 을 썼다. 결제사 호출 칸 `prepare_*` 를 `provider_call_*` 로 네 단계에 걸쳐 바꾸고, 이번 1단계는 migration 161 로 새 칸을 더해 두 칸에 같이 쓰고 옛 칸으로 판정한다.

## 2026-10-30 — Trade Party and Withdrawal Retention

- 사용자 결정을 [raw source](raw/2026-10-30-trade-party-withdrawal.md)에 기록하고 [ADR-0034](decisions/ADR-0034-trade-party-and-withdrawal-retention.md)를 새로 썼다. 거래 기록은 회원 대신 거래 당사자(`party_id`)를 가리키고, 탈퇴는 회원 행만 지우며, 기록별 기한이 지나면 하루 한 번 파기한다.
- [Credit Commerce Domain](domains/credit-commerce.md)의 유일 제약 칸 이름을 `party_id` 로 고쳤고, [ADR-0001](decisions/ADR-0001-member-identity-persistence.md) Reconsider When 의 soft delete 전제를 지금 동작으로 바꿨다.
- migration 160. 검증하지 못한 것: dev·prod 에 끈 끊긴 기록이 몇 건인지, backoffice 가 같은 DB 칸을 다른 곳에서도 읽는지.

## 2026-10-30 — Purchase Credit Expiry Settings Missing Fail Closed

- 구조 점검 F01 ⑨·F02 ⑥ 선행 수정을 [Credit Commerce](domains/credit-commerce.md) Credit Expiry Lifecycle 절에 반영했다. 만료 설정 두 행이 없거나 틀리면 결제를 열지 않고(503 `CREDIT_GRANT_UNAVAILABLE`), 연 뒤 사라졌으면 확정 때 보상 취소하고 같은 코드로 답한다(500 으로 새지 않는다). 같은 원인인 구글 인앱 지급도 같은 읽기 함수를 쓴다. 마이그레이션 없음. 운영 배포는 하지 않았다.

## 2026-10-30 — Overseas Adult Settings Missing Fail Closed

- 구조 점검 F09 ⑧ 선행 수정을 [Content Access](domains/content-access.md) 해외 절에 반영했다. `adult.*` 세 행이 없거나 틀리면 500 대신 그 행에 기대는 판정만 닫는다(차단 나라 → 해외 전체 막음, 차단 주 → 미국 전체 막음, 신고 스위치 → 꺼짐). 마이그레이션 없음. 운영 배포는 하지 않았다.

## 2026-10-30 — One Close Function for Calls

- 사용자 결정을 [raw source](raw/2026-10-30-call-end-marker-every-close.md)에 기록하고 [ADR-0020](decisions/ADR-0020-conversation-progression-ownership.md) 「Public Completion Contract」 절의 마커 문장을 바꿨다. 통화를 `ended` 로 바꾸는 일곱 길이 `finalization.close_call` 하나를 지나 `call_end` 마커를 하나 남긴다. 방이 없으면 마커만 건너뛴다.
- [ADR-0003](decisions/ADR-0003-erd-v2-restructure.md) 통합 로그 항목에 같은 규칙과 「목록에서 지운 방은 시스템 마커로 되살아나지 않는다」를 더했다.

## 2026-10-29 — One Order per Billing-Key Charge

- [원문 근거](raw/2026-10-29-billing-charge-single-order.md)를 캡처하고 [ADR-0021](decisions/ADR-0021-portone-payment-integration.md)에 합성했다. 빌링키 결제는 `Idempotency-Key` 하나에 주문 하나이고 결제 호출은 첫 임대에서 한 번만 걸며, 200 이 아닌 결과는 조회로 정한다. worker 는 결과를 모르는 빌링키 결제를 조회로만 정한다.
- migration 은 없다. 임대 칸 이름 변경은 별도 릴리스 단계로 남겼다.
- 검증하지 못한 것: 빌링키 결제의 웹훅 도착 여부, 502 `PG_PROVIDER` 뒤 FAILED 기록이 남는지.

## 2026-10-29 — Single Entry for Store Purchase Grants

- [원문 근거](raw/2026-10-29-iap-single-entry.md)를 캡처하고 [ADR-0031](decisions/ADR-0031-store-in-app-purchase.md)·[Credit Commerce](domains/credit-commerce.md)에 합성했다. 두 스토어의 지급 입구 규칙(정회원·구매 회원 일치·이미 지급한 거래가 스위치보다 먼저)을 `iap/purchase.py` 하나로 모았다.
- 검증하지 못한 것: 실제 Play 응답에 `obfuscatedExternalAccountId` 가 AND 가 실은 값 그대로 오는지(문서 근거), 실기기 복구 흐름.

## 2026-10-29 — Stage Challenge Credit Is Not Refunded

- 사용자 결정을 [raw source](raw/2026-10-29-stage-challenge-no-refund.md)에 기록하고 [Credit Commerce Domain](domains/credit-commerce.md) 「Call Credit」 절의 「플레이하지 못한 판 환불」을 「도전 값은 돌려주지 않는다」로 바꿨다. `call_billing.refund_unplayed_calls` 와 통화 시작의 호출을 걷어 냈다.

## 2026-10-29 — Retire Non-stream Chat Turn POST

- [사용자 결정 원문](raw/2026-10-29-retire-non-stream-chat-send.md)에 따라 비스트림 `POST /conversations/{ref}/messages` 를 은퇴하고 [CONTRACT-0001](contracts/CONTRACT-0001-conversation-send-message.md)을 `deprecated` 은퇴 기록으로 줄였다. [Credit Commerce Domain](domains/credit-commerce.md)·CONTRACT-0005·ADR-0007·ADR-0008·ADR-0025·ADR-0032·라우터 줄을 지금 동작으로 고쳤다. 커밋·배포는 하지 않았다.

## 2026-10-29 — Single Entry for Payment Preparation

- [원문 근거](raw/2026-10-29-payment-prepare-single-entry.md)를 캡처하고 [ADR-0021](decisions/ADR-0021-portone-payment-integration.md)에 합성했다. 결제사 준비 호출은 준비 임대를 잡은 요청만 걸고, 준비 단계 전이는 `orders.transition()` 으로만 하며, worker 는 기한 지난 준비만 닫는다.
- migration 156 과 `docs/schema.sql` 에 `prepare_available_at` 제거와 PREPARING 기한 부분 인덱스를 반영했다.
- 검증하지 못한 것: 실제 포트원이 같은 paymentId 의 두 번째 사전등록에 무엇을 답하는지, prod 발생 여부.

## 2026-10-27 — Attempt Fence for Unacknowledged Dispatch

- [ADR-0020](decisions/ADR-0020-conversation-progression-ownership.md)에 Attempt Fence 절을 더했다. `accepted`를 못 받은 시도는 요청 안과 정기 확인에서 Chat fence로 확정하고 기존 종단 반영 경로로 묶는다.
- 시도를 보내는 요청이 reconcile claim을 쥐어 정기 확인이 진행 중인 POST를 fence하지 못하게 했다.
- 배포는 Chat fence가 모든 replica에 올라간 뒤다. 커밋·배포는 하지 않았다.

## 2026-10-21 — Android Adult Content and All Characters

- [대표 지시 원문](raw/2026-10-21-android-adult-content.md)을 남기고 [Content Access Domain](domains/content-access.md)에 Android Switch 절을, [CONTRACT-0002](contracts/CONTRACT-0002-explore-feed.md)에 안드로이드 노출·잠금 카드 규칙을 더했다.
- 스위치 셋은 migration 149(`android.adult_content_enabled` false · `android.all_characters_enabled` true · `android.identity_verification` false). 배포·DB 적용은 하지 않았다.

## 2026-10-21 — Apple Purchase Readiness

- [Apple 인앱결제 준비 기록](raw/2026-10-09-apple-iap-readiness.md)에 근거해 구매 전 서버 상태 확인과 회원별 appAccountToken을 추가했다.
- Apple 인앱으로 산 크레딧은 만료되지 않게 하고, 판매 중지 뒤에도 이미 지급한 거래는 재확인할 수 있게 했다. 기존 지급 데이터 점검은 별도 운영 작업이다.

## 2026-10-21 — In-app Identity Verification

- [대표 지시 원문](raw/2026-10-21-in-app-identity-verification.md)을 남기고 [ADR-0021](decisions/ADR-0021-portone-payment-integration.md)에 앱 WebView 본인인증 절을 더했다.
- 서버 코드는 `app/api/routes/identity_app.py`(토큰 없는 HTML 페이지와 앱이 가로채는 두 주소). 배포·DB 적용은 하지 않았다.

## 2026-10-21 — Chat Message Credit

- [대표 지시 원문](raw/2026-10-21-chat-message-credit.md)을 남기고 [Credit Commerce Domain](domains/credit-commerce.md)에 Chat Message Credit 절과 재도전 과금 확인을, [CONTRACT-0001](contracts/CONTRACT-0001-conversation-send-message.md)에 402·환불 규칙을 더했다.
- 서버 코드는 `app/services/credit/chat_billing.py`, migration 148(`price.chat_message_cost`). 배포·DB 적용은 하지 않았다.

## 2026-10-13 — Unified Locale Final Local Verification

- [구현 근거](raw/2026-10-13-unified-account-locale-implementation.md)에 A/B/C 별도 릴리스와 최종 결과를 기록했다. PostgreSQL 전용 URL 두 개를 명시한 전체 pytest 3,158개가 실패·건너뛰기 없이 통과했고, C·migration 이력 21개와 기존 앱 계약 51개도 통과했다.
- 독립 코드 검토에서 수정이 필요한 결함은 발견되지 않았다. schema·ERD를 C 상태로 갱신하고 API의 두 호환 필드는 유지했다. 운영 fleet·DB 보정·배포·실제 Hindi 발행 및 통화 수용은 미수행으로 남겼다.

## 2026-10-13 — Unified Locale Runtime Releases

- 최신 원격 `52d3771`을 별도 작업 사본에 통합하고 A 임시 두 컬럼 저장과 B preferred-only ORM/런타임을 분리했다. 원본 저장소의 기존 미커밋 파일은 보존했다.
- A에서 PostgreSQL을 포함한 관련 테스트 248개가 통과했고, B 코드의 컬럼 삭제 후 인증·회원·새 통화·worker 복구·seed 검증 15개가 통과했다. 보정 도구는 B/C 패키지에서 실행을 거절한다. 운영 데이터 보정·배포·실제 Hindi 제공은 수행하지 않았다.
- 후속 C는 기존 `137_media_app_hidden`을 부모로 쓰는 `138_drop_member_content_locale`이며 A/B artifact에 포함하지 않는다. [runbook](../docs/runbooks/unified-account-locale.md)의 fleet·rollback·Hindi 수용 gate를 유지한다.

## 2026-10-13 — Unified Account Locale Staged Transition

- [승인된 PRD/LLD 결정](raw/2026-10-13-unified-account-locale-prd-lld.md)을 ADR-0023·0025·0029에 합성했다. 독립 UI/콘텐츠 설정과 2026-10-12의 두 컬럼 영구 유지 계획을 명시적으로 대체하고 A 임시 저장·B preferred-only 런타임·C 별도 DROP을 구분했다.
- 소스 저장소의 미커밋 2026-10-12 plan/spec/raw와 기존 index/log 추가를 먼저 공유 clone에 복사했다. 과거 raw와 maintenance entry를 보존하고 plan/spec에 superseded 배너를 추가했다. 소스 저장소는 수정하지 않았다.
- [현재 계획](../docs/superpowers/plans/2026-10-13-unified-account-locale.md)과 [runbook](../docs/runbooks/unified-account-locale.md)에 NULL/ko 미선택·비기본 NULL 이관·조건부 보정·백업의 reverse overwrite 금지·전체 실행 digest와 B 이상 rollback gate를 기록했다. Backoffice locale 없는 Member mirror, Member를 제외하는 schema 비교, seed의 실제 schema 반사와 local mirror 생성기를 읽기만 조사했다.
- 초기 `84630` 조사 근거와 fetched upstream의 `137_media_app_hidden`을 구분하고 예정 C revision을 `138_drop_member_content_locale`로 정정했다. 실제 통합·배포·운영 보정·C 삭제·Hindi 발행/통화 완료는 이 기록으로 주장하지 않는다. HTML과 `docs/schema.sql`은 C 소유자에게 남겼다.

## 2026-10-12 — Unified Account Locale Planning

- [사용자 의도](raw/2026-10-12-unified-account-locale-plan.md)를 pending raw로 캡처하고 별도의 설계·구현 계획을 작성했다. 기존 두 설정의 독립성을 단일 계정 언어 규칙으로 바꾸는 제안이며, 현재 ADR의 동작을 구현 완료로 변경하지 않았다.
- 관련 저장소를 원격 main으로 갱신하고 언어 저장·조회·Voice 선택·세션 복구의 경계를 확인했다. 기존 코드와 충돌하는 테스트의 변경, NULL 계정 보존, 조건부 데이터 보정, 실제 힌디어 Voice 준비를 계획에 포함했다.

## 2026-10-09 — Character hashtags in profile card

- [사용자 요청](raw/2026-10-09-character-tags.md)을 ADR-0029에 합성했다. revision 134가 `character_profile_card.tags`와 CHECK를 더하고, 탐색·프로필 응답이 언어별 태그를 한국어 카드 폴백과 함께 싣는다.

## 2026-10-09 — Turn Observation Pass-through

- [사용자 요청](raw/2026-10-09-turn-observation.md)을 [CONTRACT-0005](contracts/CONTRACT-0005-turn-observation.md)로 합성하고 [CONTRACT-0001](contracts/CONTRACT-0001-conversation-send-message.md)에 `observation` 필드를 더했다. 저장하지 않고 chat-svc 로 넘기기만 한다.

## 2026-10-07 — Hindi content on latest main

- [사용자 요청](raw/2026-10-07-hindi-locale.md)을 ADR-0023·0025·0029에 합성했다. 최신 main `be66f13`의 UI 언어 지원과 통화 검증을 재사용하고 회원·프로필 카드·인트로 패널의 콘텐츠 언어 `hi`를 revision 125로 추가했다.
- `AGENTS.md`와 최신 Task Routing에 따라 Auth Domain, ADR-0003·0019·0023·0024·0025·0029, `docs/erd.html`, `docs/schema.sql`을 확인했다. API 문서와 언어 명세를 갱신하고 문서의 잘못된 도입 revision을 실제 089·114로 정정했다.
- 최신 원격 main이 기존 기준보다 57 commit 앞서 있어 원본 변경을 stash로 보존하고 fast-forward한 뒤 중복과 충돌을 해소했다. 기존 migration은 수정하지 않았으며 언어별 Voice가 없을 때의 409와 복구 요청의 고정값을 유지한다.
- 전용 PostgreSQL 16.15에서 전체 pytest 2,772건과 실제 PostgreSQL 케이스 210건을 통과했다. migration 125 여섯 케이스와 세션 복구를 검증했으며 API 임시 DB를 모두 삭제하고 공용 서버는 유지했다. 프로필 카드·인트로의 정본이 저장소 묶음임을 확인하고 별도의 힌디어 저작 필요 사항을 ADR-0029에 기록했다.
- 후속 사용자 요청에 따라 두 JSON 정본에 힌디어 프로필 7개와 인트로 21세트·패널 243개를 추가하고 한국어 원문의 바이트·값과 모든 비언어 메타데이터를 보존했다. 실제 적재와 `GET locale=hi`의 신규 테스트 두 건을 실패에서 통과로 바꿨으며, 전체 pytest를 반복하지 않고 프로필·인트로 관련 회귀 51건을 통과했다. 언어별 패널과 한국어 legacy 단계 필드의 경계를 ADR-0029와 보고서에 명시했다.

## 2026-09-30 — Morning call integration

- 전체 CI에서 발견한 모닝콜 워커의 DB 역할 누락을 고쳤다. 스케줄러와 발송 단계에 공통 DB 작업 제한·취소 정리를 적용하고 외부 HTTP 중 permit을 반환하는 회귀 검증을 추가했다.
- 보존된 모닝콜 예약·스케줄러·발송 워커를 최신 main에 통합했고 마이그레이션을 `101_morning_call`로 옮겼다.
- iOS·웹·Android 예약 화면은 서버를 원본으로 사용한다. iOS는 알림 회차를 조회한 뒤 수락한 통화 ID로 진입하며, 이전 기기 전용 예약을 정리한다.
- [Morning Call Domain](domains/morning-call.md)과 [운영 안내](../docs/morning-call.md)에 지원 범위와 검증 조건을 기록했다. 실기기 수신은 FCM 발송 자격증명과 APNs 설정을 준비한 뒤 별도로 검증해야 한다.

## 2026-09-29 — Defects fixed from the settings audit

- [조사 중 나온 결함](raw/2026-09-29-defects-found-in-settings-audit.md)을 기록했다. 유료 사진 해금이 크레딧을 빼게 했고, FCM 오류는 상태 코드가 아니라 오류 코드로 판정하며, 가입 연령 기준일 계산을 한 곳으로 모아 2월 29일 예외를 없앴다.
- [Credit Commerce Domain](domains/credit-commerce.md)에 사진 해금의 요청 모양과 오류를 더했다.
- 재수신 경로가 스트림 스위치를 보지 않는 것은 의도한 동작이라 고치지 않았다.

## 2026-09-29 — Service name and AI processor disclosure

- [사용자 결정](raw/2026-09-29-service-name-and-ai-processor-disclosure.md)을 [ADR-0027](decisions/ADR-0027-legal-ai-processor-disclosure.md)로 합성했다. 서비스 이름은 Ping 이고 회사명 dokilabs 와 나눠 적는다.
- 개인정보처리방침의 AI 처리업체 목록을 선언한 목록(`LEGAL_AI_PROVIDERS`)에서 렌더링한다. 호출하지 않던 Grok 을 빼고 Fish Audio 와 Langfuse 를 더했다.
- 이용약관 v3 와 개인정보처리방침 v2 를 세 언어로 동결했다(시행일 2026-09-29). 묶음 동의 버전이 3 으로 올라 전 회원이 다시 동의한다.
- ADR-0027 에 충돌 표시를 남겼다. 약관은 Fish Audio 유료 플랜을 전제로 하는데 voice-svc 의 배포 설정은 무료 모델을 가리킨다. 운영을 열기 전에 맞춰야 한다.

## 2026-09-29 — Local chat generation path removed

- [사용자 승인](raw/2026-09-29-local-generation-removal.md)에 따라 도달할 수 없던 로컬 페르소나·플래너·프롬프트·LLM 완성 경로와 그 설정을 지웠다. 대사는 chat-svc가 만든다.
- [CONTRACT-0001](contracts/CONTRACT-0001-conversation-send-message.md)을 현재 동작에 맞췄다. `playback`은 항상 `null`, `model`은 `"chat-svc"`, `stage`는 받기만 한다. 오류 코드도 실제 값으로 고쳤다.
- [ADR-0008](decisions/ADR-0008-character-chat-port.md)과 [ADR-0009](decisions/ADR-0009-reply-bubble-segmentation.md)를 대체됨으로 표시했다. ADR-0012·0016·0020의 `plan_playback`·planner 서술을 고쳤다.
- 코드 주석이 가리키던 "ADR-0017"은 파일이 없다. 그 번호로 부르던 결정은 [ADR-0020](decisions/ADR-0020-conversation-progression-ownership.md)이다.

## 2026-09-29 — Environment settings versus database policy settings

- [사용자 결정](raw/2026-09-29-app-settings-store.md)에 따라 설정의 경계를 [ADR-0026](decisions/ADR-0026-app-settings-store.md)으로 기록했다. 환경마다 달라지는 값은 환경 설정에, 배포 없이 바꾸는 제품 정책은 `app_config` 행에 둔다.
- `DEBUG` 기본값을 false 로 뒤집고 `APP_ENV` 를 더했다. `.env.example` 과 `Settings` 의 키가 같은지 테스트로 고정했다.
- migration 099 가 `app_config` 에 공개 구분을 더하고 정책 행 일곱을 넣는다. 환경변수였던 세 값은 실행 시점의 환경변수에서 옮긴다. `GET /api/v1/app/config` 는 공개 행만 돌려준다.
- 같은 결정의 환경 설정 쪽을 반영했다. 토큰 발급자(`JWT_ISSUER`)를 앱 이름에서 분리하고, refresh 수명·Apple 대상 목록·카카오 `redirect_uri` 허용 목록·시계 오차, 스토리지와 메일 호출 상한, 결제 backoff 를 설정으로 뺐다. [Auth Domain](domains/auth-domain.md)과 [ADR-0002](decisions/ADR-0002-hybrid-session-tokens.md)를 맞췄다.
- 결제 자가 취소에 기간(승인 뒤 7일)을 두었고, 특별행동 가격의 코드 폴백을 없앴으며, 탐색 피드가 내린 캐릭터를 거르게 했다. [ADR-0022](decisions/ADR-0022-credit-commerce.md)와 [Credit Commerce Domain](domains/credit-commerce.md)의 가격 서술을 맞췄다.

## 2026-09-25 — Special-action credit purchase and adult enforcement

- [사용자 결정](raw/2026-09-25-special-clip-purchase-access.md)에 따라 특별행동 `paid`·`ADULT`를 실제 서버 접근 통제로 승격했다.
- migration 097이 10크레딧 공통 가격과 영구 entitlement를 추가하고, 구매·원장 차감을 원자적으로 묶는다. 잠긴 원본 URL은 API에서 제거하며 웹·iOS·Android가 동일한 잠금·구매 계약을 사용한다.

## 2026-09-25 — Legacy special-action live audit

- 094 dev 배포 후 전 캐릭터의 공개 특별행동 API를 확인해, 이서연 레거시 행동 12개가 DB에서는 미분류이고 클라이언트 `aegyo` 폴백에만 의존하는 것을 발견했다.
- [감사 근거](raw/2026-09-25-special-clip-live-audit.md)를 캡처하고 095에서 12개를 `aegyo`로 백필해 자산 분포를 총 132편(`aegyo=90`·`sexy=40`·`private=2`·`touch=0`)으로 확정했다.

## 2026-09-23 — Character Voice per Member Language

- 사용자 결정을 [원문 근거](raw/2026-09-23-character-voice-language.md)로 캡처하고 [ADR-0025](decisions/ADR-0025-character-voice-language.md)에 합성했다. [ADR-0018](decisions/ADR-0018-character-voice-id-uuid.md)을 `superseded`로 내리고 루트 라우팅·decisions·raw 카탈로그를 갱신했다.

## 2026-09-23 — Special-action paid and adult display flags

- 특별행동 영상별 유료·성인 분류 요청을 [원문 근거](raw/2026-09-23-special-clip-content-flags.md)로 캡처하고 ADR-0014·Content Access·Credit Commerce에 합성했다.
- 신규 `character_clip`과 레거시 `character_action` 모두 `action_category`·`access_tier`·`audience_rating`을 저장한다. 특별행동 4개 섹터는 `aegyo`·`touch`·`sexy`·`private`이고 분류 전 일반 클립은 `NULL`이다. 기존 유료·성인 표시값은 `free`·`ALL`로 보존하며, 실제 구매 권한과 성인 접근 차단은 이번 범위에 포함하지 않는다.
- `touch`와 `aegyo` 분류는 별도로 유지하되, 내보낸 검수값에 따라 현재 `touch` 28편은 `aegyo`로 저장한다. 박세라 `다리 벌려 앉기`·`끈 내리기`만 `paid`·`ADULT`로 초기화하고, 나머지는 `free`로 둔다.

## 2026-09-20 — Reply Suggestions

- 사용자 요청을 [원문 근거](raw/2026-09-20-reply-suggestions.md)로 캡처하고 [public 계약](contracts/CONTRACT-0004-reply-suggestions.md)에 합성했다. 인증과 추천 생성의 책임, 읽기 전용 원장 조회, 시간 제한과 입력창 선택 동작을 기록했다.
- main의 CONTRACT-0003은 이미 커밋된 턴 음성 다시 듣기가 쓰고 있어, 충돌 해소 과정에서 추천 답변 계약을 CONTRACT-0004로 재번호했다.
- 검증하지 못한 것: 실제 모델 품질과 운영 활성화는 코드 구현과 분리된 후속이다.

## 2026-09-18 — Durable Payment Preparation and Outbox

- [결제 사전등록과 메일 outbox 결정](raw/2026-09-18-payment-preparation-outbox.md)을 캡처하고 ADR-0021에 합성했다. DB와 PortOne 사이 중간 장애는 `PREPARING` 주문과 lease worker가 복구하며, 결제 확정·크레딧 지급·메일 outbox는 같은 DB transaction에서 커밋한다.
- migration 081과 `docs/schema.sql`·`docs/erd.html`에 회원별 멱등성 키, 준비 재시도 필드, 범용 `outbox_event`를 반영했다. 대기 작업이나 준비 중 주문이 있으면 downgrade가 데이터를 버리지 못하게 막았다.
- 검증: 기존 결제·관리자 API, 신규 멱등성·worker 테스트와 실제 PostgreSQL 임시 DB migration 왕복이 통과했다. 실제 PortOne 결제와 SES 메일은 운영 키·verified sender가 없어 검증하지 않았다.

## 2026-09-18 — Retire Relationship Axes and Run Baseline Plumbing

- [원문 근거](raw/2026-09-18-retire-relationship-axes.md)를 캡처하고 migration 080으로
  `member_character`의 은퇴한 4축·갱신시각과 `chat_run_finalization.affinity_base`를
  제거했다. `RunIdentity.affinity_base`와 등록·claim·lifecycle 기준값 배관도 함께 정리했다.
- `registered_run_identity`가 기준값 NULL을 이유로 원격 조회로 빠지는 죽은 최적화 경로를
  없앴다. 등록된 행은 member·character·stage identity만으로 재사용한다.
- `Settlement.axes`, `StoredSettlement.axes`, `LifecycleResult.axes`,
  `MemberStageSettlement.axes` 및 `apply_settlement(..., axes=...)`는 wire 계약과 과거
  원장 기록으로 유지했다.
- migration lane은 56 passed였고, 전체 스위트는 1725 passed, 117 skipped였다. 별도
  임시 PostgreSQL DB에서 080 upgrade가 컬럼을 제거하고 downgrade가 값을 복구하지 않은
  채 server default 없는 컬럼을 되살리는 것도 확인했다.

## 2026-09-14 — Schema Review Fixes: Room Pair Unique, affinity_base, video_chatting.status

- 심층 스키마 리뷰 지적 가운데 1·3·4번을 [원문 근거](raw/2026-09-14-schema-review-fixes-room-unique-affinity-status.md)로 캡처하고 `docs/schema.sql`의 077–079 부록과 `docs/erd.html`에 합성했다. 세 변경 모두 저장소가 이미 지키던 규약을 데이터 모델이 강제하게 만드는 작업이다.
- 1번은 `chatting_room`에 `uq_chatting_room_member_character`(`member_id`, `character_id`)를 더했다. 이미 생긴 중복 방은 쌍별 최소 id를 생존자로 삼아 병합하고, `chatting_room.id`를 참조하는 `chatting_history`와 `chat_stream_turn`의 FK를 생존자로 재지정한 뒤 생존자의 `last_chatting_id`를 최신 이력으로 다시 계산했다. 방 생성 경로는 `app/services/chatting_room.py`의 `get_or_create_room`·`get_or_create_member_character`로 모으고, SAVEPOINT 안에서 INSERT가 `IntegrityError`를 내면 재조회해 경합을 흡수한다.
- 3번은 `member_character.affinity_base`를 지우고 그 값을 읽고 쓰던 `relationship.start_run`·`settle_run`을 제거했다(migration 078). run의 시작 4축 정본은 `chat_run_finalization.affinity_base`이고 델타를 내는 곳도 정산 경로 하나뿐이었다.
- 4번은 `video_chatting.status`를 `NOT NULL`로 올리고 `ck_video_chatting_status` CHECK를 걸었다(migration 079). 백필은 타임스탬프를 원천으로 삼되 이미 유효한 값은 덮지 않았고, 값 집합은 `VideoChattingStatus`(StrEnum)에서 만들어 두 곳에 손으로 적지 않는다.
- 세 작업은 서로 다른 워크트리에서 병렬로 구현했는데, 세 리비전이 모두 `061_chat_history_refs`를 부모로 삼아 head가 넷으로 갈라졌다. `test_clean_rollout_chain`의 `_heads()` 단언과 `alembic upgrade head`가 성립하도록 076 뒤에 이어 붙이는 방식을 택해 077·078·079로 재번호했고, 통합 워크트리에서 체리픽으로 합쳤다.
- 검증: `MIGRATION_TEST_DATABASE_URL`을 붙인 전체 스위트에서 1767 passed, 73 skipped가 나왔다. 신규·관련 21개 테스트도 개별로 통과했고, `test_migrated_schema_matches_runtime_metadata`가 마이그레이션 결과와 런타임 메타데이터의 컬럼·제약·인덱스 일치를 확인한다.
- 검증하지 못한 것: 077의 병합은 비가역이라 downgrade가 유니크 제약만 떼며 병합으로 지운 방은 복원되지 않는다. 재지정 대상 FK 테이블은 코드에 하드코딩되어 있어 새 참조 테이블이 생기면 함께 고쳐야 한다. 큰 중복 집합이 `statement_timeout` 10초 안에 끝난다는 보장은 없고, 경합 회귀는 실제 동시 트랜잭션이 아니라 monkeypatch로 `IntegrityError`를 주입한다. `declined`는 여전히 코드가 쓰지 않으며, 079가 `started_at`만 있는 행을 `active`로 백필한 결과가 실제 살아 있는 통화라는 보장도 없다. `docs/schema.sql`과 `docs/erd.html`에는 부록으로만 반영했으므로 문서 전체 재생성은 별도 작업이다.

## 2026-09-11 — Voice Retire Guard Race Accepted

- [사용자 결정](raw/2026-09-11-voice-retire-guard-race-accepted.md)을 캡처하고 ADR-0018에 합성했다. 사용처 조회와 retire 사이에 잠금이 없어 조회 직후 새로 지정된 Voice가 retire될 수 있는 창을 알려진 한계로 감수한다. Accepted Downsides로 옮기고 Reconsider When에 재검토 조건을 더했다.
- 사용처 조회 경로가 backoffice 레포 로컬 `main`(`c9dae1b`)에 들어가 ADR-0018의 "미병합" 서술(Decision 구현 상태, Evidence)을 고쳤다. Open Questions에는 호출자(백오피스 voice-svc retire 차단) 구현과 `POST /voices/validate` 도입 여부만 남았다.
- 경합 시 영향은 "통화 음성이 실패할 수 있다"까지만 적었다. retire된 Voice로 발화 접수가 거절된 뒤 자막으로 떨어지는지는 코드로 확인하지 않았다.

## 2026-09-11 — Voice Usage Lookup Contract

- [사용자 승인 계약](raw/2026-09-11-voice-character-lookup-contract.md)을 캡처하고 ADR-0018에 합성했다. 백오피스 voice-svc retire 가드가 쓰는 사용처 조회 경로는 backoffice api-svc `GET /api/v1/admin/voices/{voice_id}/characters`이고, 인증은 기존 어드민 Bearer JWT(`require_admin`)다.
- 응답은 `character.voice_id`가 그 UUID인 캐릭터를 활성 여부와 무관하게 `id` 오름차순으로 담은 `items`다. 목록이 비어 있지 않거나 호출이 실패하면 retire를 막는다(fail-closed).
- 구현은 backoffice 레포 `feat/voice-character-lookup` 브랜치에 있고 아직 병합되지 않았다. 호출자(백오피스 voice-svc) 구현과 `POST /voices/validate` 존재 검증 도입 여부는 ADR-0018 Open Questions에 남겼다.


## 2026-09-11 — Character Voice Authority Correction

- [사용자 결정과 코드 확인](raw/2026-09-11-character-voice-authority-and-retire-guard.md)을 캡처하고 ADR-0018에 합성했다. 새 캐릭터의 처음 `voice_id`는 시드 번들이 싣고 이후 정본은 api-svc DB다. `scripts/seed.py` `load`가 PK가 이미 있는 행을 비교 없이 건너뛰므로 어드민에서 바꾼 값을 배포가 덮지 않는다. Voice UUID 발급자는 백오피스 voice-svc로 정정했다.
- ADR-0018 Open Questions의 시드 번들 갱신 절차를 해소로 기록했다. 사용 중인 Voice의 retire 차단은 결정된 방향이지만 구현 전이라 열린 질문으로 남겼다. `POST /voices/validate` 존재 검증이 없다는 서술은 여전히 사실이다.
- CONTRACT-0003 관련 문서 줄, `docs/character-onboarding.md` 배포 전제, `docs/schema.sql` 머리말, `app/models/character/character.py` 주석을 같은 표현으로 맞췄다. `docs/schema.sql`은 재생성하지 않았다.

## 2026-09-10 — Call Speaker Mute and Turn Voice Replay

- [사용자·설계 결정](raw/2026-09-10-call-speaker-toggle-and-voice-replay.md)을 캡처하고 CONTRACT-0003 을 신설했다. 커밋된 스트림 턴의 voice-svc 저장 WAV 를 매니페스트·파트 두 엔드포인트로 중계하며, signed URL 을 도입하지 않고 호출자 Bearer 아래 바이트를 넘긴다(ADR-0007 유예 유지). 소유권은 `resolve_owned_turn` 이 공용으로 판정하고, 오프닝이 `turn_no` 0 을 커밋하므로 준비 여부는 `is None` 으로만 본다.
- 스피커 토글은 클라이언트 음소거 전용이라 전송 계약을 바꾸지 않는다. CONTRACT-0001 에는 `tts_client_id` 가 없으면 서버가 언제나 mp3 를 합성한다는 기존 규칙을 스피커 상태와 무관하다는 문장과 함께 명시했다 — 합성이 늘 일어나야 다시 듣기 자산이 남는다.
- 같은 문서에서 기존 drift 를 보정했다. 요청 예시의 `tts_client_id`·`stage` 와 응답 예시의 `audio_url` 이 코드에는 있는데 문서에 없었다. 와이어 동작을 바꾸지 않는 누락 보정으로 기록했다.
- `docs/api-capacity.md` 에 재생 클라이언트가 `CHAT_REST_SHORT_CONCURRENCY`·`CHAT_REST_HTTP_MAX_CONNECTIONS` 를 opening 해석과 공유하고 제한 시간이 10초라는 사실을 추가했다. 상한 값은 바꾸지 않았으며 실부하 계측은 하지 않았다.
- 검증하지 못한 것: prod 는 `RQC_TEXT_ONLY_BETA=true` 라 재생할 소리 자체가 없어 실사용 확인이 불가능하다. iOS 이식은 사용자 결정에 따라 후속이다.

## 2026-09-10 — API Process Role Separation

- [승인된 역할 분리](raw/2026-09-10-api-process-roles.md)를 ADR-0017과 API Capacity에 합성했다. HTTP 관찰자와 durable control 소비자의 수명, rollback 중 ACK 지속, fleet 총량 검증의 별도 책임을 기록했다.

## 2026-09-09 — Chat-Owned Lifecycle Execution

- [사용자 승인](raw/2026-09-09-chat-owned-lifecycle-execution.md)을 ADR-0017에 합성했다. API의 사업 상태 소유권과 공개 종료 완료 계약을 유지하면서 Chat의 영속 종료 명령·평가 대기·완료 claim과 ACK 경계를 명시했다.
- migration 070의 명령·digest·ACK 상태를 schema와 ERD에 반영했다. 유한 이력 batch와 준비·실행 슬롯 분리, 미ACK 작업의 rollback 보존과 별도 원격 확인 절차를 기록했다.

## 2026-09-09 — Retryable Observer Capacity Rejection

- [공유 용량 원문](raw/2026-09-08-api-shared-capacity.md)에 세션 관찰자 거절이 opening 502로 바뀌던 원인과 승인된 수정 범위를 추가하고 `docs/api-capacity.md`에 합성했다. 상한 거절의 재시도 메타데이터, 마지막 완료 확인, 영속 세션·종료 작업의 보존과 반복 종료의 멱등성을 기록했다.
- 상한을 변경하지 않았으며, 이 오류 계약 수정이 기존 1,000명 시험의 실패를 통과로 바꾸거나 처리량 개선을 입증하지 않는다는 검증 경계를 유지했다. 변경된 revision의 전체·부하 검증은 별도로 필요하다.
- 보존된 자료에서 첫 opening의 유한 결과 반영이 늦어 인사 이력이 생략되는 별도 경계를 확인했다. 같은 원문과 용량 문서에 접수 시각으로 늦은 opening을 구분하는 기준, 정본 이력 순서·최신 메시지·재조회 멱등성의 보존과 과거 누락 행의 자동 보정 제외를 기록했다.
- 후속 검토에 따라 새 PostgreSQL 턴의 접수 시각은 pair 잠금 뒤 INSERT의 DB 실행 시각으로 고정했다. 호스트 시계 오차와 이전에 시작된 트랜잭션에서도 순서가 유지되는 실제 PostgreSQL 회귀와, 추가 조회·migration·과거 행 변경이 없다는 범위를 같은 원문에 기록했다.

## 2026-09-09 — Durable Chat Stream Reconciliation and Backlog Capacity

- [승인된 복구·적체 범위](raw/2026-09-09-chat-stream-reconciliation-capacity.md)를 캡처하고 [ADR-0017](decisions/ADR-0020-conversation-progression-ownership.md)에 합성했다. 미완료 참조의 due 순서·fenced lease·누락 backoff, 닫힘을 확인한 뒤의 퇴역, 회원·캐릭터별 DB 상한을 기록했다.
- `docs/schema.sql`과 `docs/erd.html`에 migration 065의 네 컬럼, 두 CHECK와 세 index를 반영했다. claim을 drain하고 호환 reader를 준비하기 전에는 downgrade하지 않는 복구 경계를 함께 기록했다.
- `docs/api-capacity.md`에 065 전 로컬 100명 시험의 180/180·800/800 성공 범위와 합성 provider 조건을 남겼다. 065 이후 과부하, 1,000명, 실제 provider 및 iOS 검증은 완료되지 않은 범위로 구분했다.

## 2026-09-08 — Shared API Capacity

- [승인된 용량 범위](raw/2026-09-08-api-shared-capacity.md)를 캡처하고 [ADR-0017](decisions/ADR-0020-conversation-progression-ownership.md)에 합성했다. 이력 압력에서 보호되는 정산 예약분과 HTTP 관찰자 수명, 제공자 할당량의 명시적 강제 적용 조건을 기록했다.
- `docs/api-capacity.md`에 설정, 모바일 오류 fixture, 프로세스 합산 검증과 스키마를 변경하지 않는 배포 범위를 기록했다.
- 통합 검토에 따라 PostgreSQL 풀·연결·SQL·잠금·명령 제한과 정산 DB 작업·정리 제한을 추가했다. 기존 풀 5+10을 유지하고 claim·취소 drain·재시도 기록을 포함한 기본 lease 402.75초의 계산식을 기록했다. SQLite 경계 검사를 유지하고 별도 PostgreSQL 검증 DB가 필요한 검사를 분리했다.
- 후속 독립 리뷰에서 invalidate 시간 초과가 본문의 취소를 덮어 polling이 계속되는 경계를 발견했다. 취소 상태를 정리 완료까지 보존하고, 정리 오류와 별개로 취소를 다시 전달한다. 실제 작업자 종료와 timeout·연결 오류 회귀를 추가했다.

## 2026-09-08 — Chat-Owned History Retrieval

- [사용자 피드백과 선택](raw/2026-09-08-chat-history-retrieval-simplification.md)을 [ADR-0017](decisions/ADR-0020-conversation-progression-ownership.md)에 합성했다. 새 스트리밍 본문은 Chat에서 조회하고 API에는 기존 메시지 ID와 연결 정보만 유지한다.
- 기존 정산 작업자의 완료 확인, 기존 본문·사진·통화 호환성, migration 060과 참조 데이터의 롤백 제약을 기록했다.
- `docs/schema.sql`과 `docs/erd.html`에 참조 필드와 요청 식별값을 반영했다. 실제 배포와 기존 데이터 삭제는 이번 변경 범위에 포함하지 않는다.

LLM maintenance session의 연속성 기준이다. 최근 entry만 유지하고 오래된 entry는 반기 단위로 `log-archive/`로 회전한다.

## 2026-07-09 — backend2 LLMWiki 이식 및 세션 결정 기록

- 구 백엔드의 LLMWiki 시스템(정책·스키마·템플릿·CLI `scripts/llmwiki`·agent-skills·PR 템플릿)을 backend2로 이식했다. 구 백엔드의 stale 기능 콘텐츠(post/feed 도메인·구 스키마·구 API 계약·stateless-auth ADR)는 이식하지 않았다("시스템만 + 백지 기록" 방침).
- 이 세션의 durable 결정을 `raw/2026-07-09-backend2-reconstruction-and-phase-a.md`로 캡처하고 ADR-0001~0006으로 합성했다: 로그인 DB 영속화, 하이브리드 토큰, ERD v2 재설계, 카운터 전략, opaque cursor(재이관), pragmatic layered(재이관).
- 신규 도메인 문서 `domains/auth-domain.md`를 작성했다. 나머지 도메인(character·shorts·gallery·conversation·credit)은 `docs/api-spec.html`·`docs/erd.html`을 참조하며 Phase B에서 필요 시 문서화한다.
- 읽은 것: 구 백엔드 `llmwiki/policy.md`·`schema.json`·templates·ADR-0002/0007·raw/log 형식.
- 갱신한 것: policy.md의 source_refs·related_docs를 backend2 기준으로 정정. 필수 문서(index·llm-entry·raw/index·log) 신규 작성.

## 2026-07-15 — Task 7 production debug gate review constraint 캡처

- `debug=False`에서 conversation dev 폴백을 열지 않아야 한다는 리뷰 제약과, `401`·`WWW-Authenticate: Bearer`·dev 멤버 미생성을 검증하는 회귀 테스트 요구를 `raw/2026-07-15-task-7-debug-gate-review.md`에 캡처했다.

## 2026-07-15 — chat-v1 최종 리뷰: handle 계약 갭 캡처

- 안드로이드가 표시명 lowercase를 캐릭터 핸들로 쓰는 크로스레포 커플링을 `raw/2026-07-15-chat-v1-handle-contract-gap.md`에 캡처했다. 두 번째 캐릭터 전 명시적 handle 운반으로 해소 필요.

## 2026-07-15 — chat-v1.1 bubble split Task 1 intent 캡처

- LLM 응답의 paragraph segmentation, segment별 history 저장, `replies[]` API 계약 전환과 LLM 실패 시 무저장 invariant를 `raw/2026-07-15-chat-v1-1-bubble-split-task-1.md`에 캡처했다. 현재 conversation contract 문서가 없어 후속 문서화가 필요하다.

## 2026-07-15 — chat-v1/v1.1 결정·계약 합성

- ADR-0008(캐릭터 채팅 코어 이식)·ADR-0009(응답 버블 분절)을 draft로 작성하고, contracts/를 신설해 CONTRACT-0001(conversation send message API)을 등록했다.
- raw 3건(task-7 debug gate, handle contract gap, bubble split task-1)을 ingested로 전환하고 각 합성 대상에 연결했다.

## 2026-07-26 — 캐릭터 고유 행동 설계 확정

- 영상통화에서 유저가 클릭으로 발동하는 캐릭터별 고유 행동을 전용 `character_action` 테이블(label·icon·sort_order, media 재사용)로 두기로 확정(ADR-0013). 과금·TTS는 범위 밖(여지만).

## 2026-07-27 — 생성 파이프라인용 클립 자산 구조 신설

- `character_clip`·`character_clip_slot`·`character_clip_trigger` 신설(마이그레이션 021, 라이브 적용). 영상을 자산(무엇인가)과 배치(언제 트는가)로 분리해 한 파일을 여러 재생 역할에 쓸 수 있게 했다. ADR-0014로 결정 기록(draft).
- `play_type`에 `followup`(말하기 뒤 연출)을 더해 5종(idle·speaking·reaction·followup·action)이 됐다. 생성 계보는 `meta`(JSONB), 수명 주기는 `status`(draft·live·retired)가 담는다.
- 무드는 `good`·`bad` 2분법으로 정했다. 생성 파이프라인이 시작 사진을 미소/무표정으로 가르는 축과 같은 축이라서다. 구 `character_video.emotion`의 3종과 어휘가 달라 이관 시 `happy`→`good` 매핑이 필요하다.
- `storage.upload()`에 `asset_id` 인자를 추가해 S3 key의 asset 폴더를 카탈로그 `clip_key`로 쓴다(`characters/{id}/calls/bow/original.mp4`). admin `/admin/characters/{id}/clips` CRUD와 공개 `/characters/{id}/call-clips` 신설.
- 기존 `character_video`·`character_action`은 그대로 두고 공존시킨다. 라이브 데이터 이관과 구 테이블 제거는 후속이다.

## 2026-07-31 — 게시글(gallery) 업로드·삭제 + 응답에 media_urls

- admin `POST /admin/characters/{id}/gallery`(여러 파일 = 게시글 1개)·`DELETE .../gallery/{gallery_id}` 신설. 기존에는 S3에만 올라가고 `gallery`·`gallery_media`에 기록이 없어 프로필 게시글에 뜨지 않았다.
- `GET /characters/{id}/gallery` 응답에 `media_urls`를 더했다(`content_order` 순). `media_ids`만으로는 클라이언트가 그릴 수 없었다.
- 게시글은 사진 여러 장을 묶는 단위라 삭제 시 딸린 S3 key를 전부 지운다(`delete_gallery_post`가 key 목록을 반환).

## 2026-07-27 — 캐릭터 고유 행동 구현 + 관리 화면

- `character_action` 신설(마이그레이션 020). storage CATEGORIES에 `actions` 추가. admin CRUD(`/admin/characters/{id}/actions`)·공개 조회(`/characters/{id}/actions`)·관리 화면(`/admin/actions`, actions.html). ADR-0013 corroborated로 갱신.

## 2026-07-20 — 통화 영상 play_type 구분

- `character_video.play_type`(idle·speaking·reaction) 추가(마이그레이션 018). emotion을 idle 무드로 재사용.
- `GET /characters/{id}/call-videos`(무드별 idle 풀·speaking·reaction) 신설. admin 업로드/수정에 play_type 입력. ADR-0012로 결정 기록(draft).
- speaking 영상은 무드 전환(시작→도착)이라 `mood_from` 컬럼 추가(마이그레이션 019). speaking = mood_from→emotion, call-videos 응답에 mood_from 포함.

## 2026-07-20 — 탐색 피드 API + iOS 연동

- `GET /api/v1/explore`(explore_video 캐릭터 피드: 신상·프로필 영상·태그)와 `POST /explore/{id}/swipe`(스와이프 기록) 신설. CONTRACT-0002로 계약 문서화(draft).
- iOS `dokilabs-ios-2`: `ExploreAPI` 서비스 추가 + `SwipeView`를 원격 피드 재생으로 연결(실패 시 목업 폴백). 시뮬레이터 빌드 성공.

## 2026-07-18 — 미디어 태깅·프로필 usage_type 결정 작성

- ADR-0010(media-level tagging + profile usage_type 표준화)을 draft로 작성했다. `tag`·`media_tag` 신설(마이그레이션 016), 프로필을 `explore_video`·`profile_photo`로 구분.
- ADR-0003의 프로필 `usage_type` 서술(`avatar|banner|profile_video`)과 코드 실제값의 어긋남을 ADR-0010 Open Questions에 기록했다(후속 정정 대상).

## 2026-07-18 — character 프로필 재정렬 결정 작성

- ADR-0011(character를 신상정보 엔티티로 재정렬)을 draft로 작성했다. 마이그레이션 017: `total_follower`·`is_online`·`introduce` 제거, `gender`·`age`·`description`·`job`·`height`·`hobby`·`likes`·`tmi` 추가.
- follower_count 기능을 접었다(응답 필드·팔로우 카운터 제거, `character_follow`는 유지). ADR-0003(is_online)·ADR-0004(total_follower)에 ADR-0011 backlink 추가.


## 2026-08-31 — 배포 계약(deploy/roles.yaml) raw 캡처

- 태스크 정의 소유권 Terraform→CD 이관(크로스레포 결정)의 api-svc 반영분을 raw로 기록했다: `deploy/roles.yaml` 신설과 CI 알림의 `roles_b64` 필드 추가. RAW-DEPLOY-ROLES-MANIFEST-20260831-001, raw/index.md 카탈로그 갱신.
- 기존 wiki와 충돌 없음(배포 토폴로지 문서 부재). ADR 승격은 배포 계약이 자랄 때 재검토.

## 2026-09-01 — moderation 라우터 등록 누락 수정 + 충돌 raw 캡처

- `routes/moderation.py`가 `router.py`에 한 번도 include 되지 않았던 누락을 수정했다(스키마 `schemas/moderation.py` 분리, blocks 조회 서비스화, 라우트 테스트 8건·표면 계약 4경로 추가).
- 수정 중 발견한 코드↔위키 충돌을 raw로 캡처했다: `services/moderation.py`의 서비스 내 `db.commit()` vs ADR-0006 "커밋은 라우트". RAW-MODERATION-ROUTER-20260901-001, 해소는 사람 결정 대기.

## 2026-09-01 — 구조 정리: 모델 역전 해소·likes 서비스화·models/video 문서화

- `models/chatting/chat_stream_turn.py`의 컬럼 enum 3개(StreamTurnStatus·GenerationExecutionMode·StreamOperationKind)를 서비스에서 모델로 옮겨 유일한 models→services 역전을 해소했다. `services/chat_stream/types.py`는 re-export로 소비자 무변경.
- `routes/likes.py`의 조회 로직(4-way join·variant 랭킹)을 `services/likes/`로 내려 ADR-0006 3계층에 맞췄다. 라우트 테스트 5건 신설.
- `models/video/`의 두 성격(레거시 통화 영상 카탈로그 vs 통화 세션 레코드)을 확인하고, 사용자 지시로 **양 트리(api-svc·backoffice) 동시 이동**을 실행했다: `character_video*` → `models/character/`, `video_chatting` → `models/chatting/`, `models/video/` 소멸. ADR-0012·0015 source path 갱신. RAW-MODELS-VIDEO-BOUNDARY-20260901-001.

## 2026-09-01 — chat-svc REST 전송 통합 raw 캡처

- `services/character/chat_svc.py`의 흩어진 HTTP 호출부(매 호출 클라이언트 8곳, base URL 3중, run_id 미인코딩)를 `services/character/chat_svc_http.py`의 `ChatSvcRest`로 통합했다. lifespan이 SSE와 분리된 REST 전용 클라이언트를 만들어 `chat_svc.set_transport()`로 주입하고, 미주입 컨텍스트는 일회용 폴백으로 돈다. 공개 함수의 None-계약은 유지.
- 결정 근거(별도 클라이언트/모듈 setter/None-계약)와 와이어 변경 2건(quote 인코딩, GET Content-Type 제거)을 raw로 캡처했다. RAW-CHAT-SVC-REST-TRANSPORT-20260901-001, raw/index.md 카탈로그 갱신.

## 2026-09-04 — S3 전역 접두어(AWS_S3_PREFIX) 제거·ADR-0007 현행 서술 갱신

- 배포 실패 조사(deployments #113/#114, `DEBUG` 중복)에서 `.env`의 `AWS_S3_PREFIX=`(빈 값)가 SSM으로 올라갈 수 없다는 사실이 드러나 접두어의 실체를 확인했다: 버킷 `dokilabs-media-prod`는 `characters/`·`tts/`가 루트이고 `media/`는 0개, 시드의 `file_store.key` 1,682행도 접두어 없음. 이 서비스는 접두어를 쓰는 함수(`upload`·`list_assets`·`delete_asset`·`asset_prefix`)를 어디서도 부르지 않았고(관리자 업로드는 backoffice 레포로 이관), 실제 쓰기 경로 `put_bytes`는 키를 그대로 쓴다.
- `aws_s3_prefix` 설정·`_prefixed`·호출자 없는 네 함수·`s3_on` 픽스처를 삭제했다. 같은 정리를 backoffice 레포(PR #1)와 `.env` 레포(PR #1)에 병행했다.
- ADR-0007 Evidence의 "현행 코드" 서술이 이미 없는 `build_key`를 가리키고 있어 현재 모양(`put_bytes` + `public_url`)으로 고쳤다. 기각 대안으로 적힌 flat `media/{uuid}.ext`는 이력이라 그대로 둔다.

## 2026-09-06 — Bubble split raw metadata link cleanup

- `raw/2026-07-15-chat-v1-1-bubble-split-task-1.md`의 `related_docs`에서 삭제된 임시 `.superpowers/sdd/task-1-brief.md` 링크를 제거했다. 역사적 본문과 `ADR-0009` 합성 연결은 변경하지 않았으며, 현재 code/test 또는 wiki contract와의 충돌은 없다.

## 2026-09-07 — Upstream API reconciliation and slot writer ownership contradiction

- 원격 main의 migration·`Character.chat_enabled`·정산 원장을 유지하고, api-svc에서 이미 폐기된 `chapter_sync.py`를 로컬 변경으로 되살리지 않았다. 온보딩 문서의 관계 진행 정본 설명은 최신 코드와 ADR-0017에 맞춰 api-svc 기준으로 정정했다.
- `docs/character-onboarding.md`와 현재 backoffice의 생성 경로는 backoffice가 모든 `CHAPTER`·`FREE_CHAT` slot UID를 발급한다고 설명하지만, ADR-0017 §8은 seed가 slot 자체를 만들고 backoffice는 내용만 동기화한다고 설명한다. 현재 생성 API와 seed snapshot을 모두 유지했으며, 별도 소유권 결정 없이 쓰기 경로를 제거하거나 동작을 바꾸지 않았다.
- 당시 편성 규칙에는 별도 전환 불일치가 있었다. 기존 가이드와 아직 통합되지 않은 기능 checkout은 3+1 편성을 강제했지만, 원격 `056_chapter_contract_relax`와 원격 backoffice main의 model/sync는 고정 개수·번호별 진입 단계 표를 강제하지 않고 mode와 nullable turn limit의 일치를 편성 형태로 요구했다. 알려진 stage와 원장 slot identity 검증은 유지됐다. 이 시점에는 사용자 승인된 저작 정책 완화를 후속 통합 대상으로 남겼으며, 아래의 같은 날짜 통합 기록에서 해소 상태를 이어 기록한다.

## 2026-09-07 — Integrated authoring readiness and deployment boundary

- 승인된 flexible authoring 정책이 backoffice에 통합되어 3+1은 기본 template로만 남았다. 실제 progression 전체와 모든 FREE_CHAT background evidence, 독립 review를 유지하며 FREE_CHAT-only 팩에는 허구의 journey를 요구하지 않는다.
- 관리 `chatReady`는 현재 catalog를 read-only로 대조하며 unavailable, incompatible, stale 또는 timeout으로 미검증이면 false를 반환한다. 이 진단은 `chatEnabled`와 `isActive`를 자동 변경하지 않으며, sole-field `{"chatEnabled":false}`는 catalog 호출 없이 긴급 차단한다.
- 최종 schema owner head는 api-svc `057_drop_stage_opening_columns`와 chat-svc `0007_authoring_workspace`다. live RDS 상태와 구 authoring migration의 미배포 전제는 확인하지 않았으므로 rollout 선행 조건으로 남겼다.
- fresh-user FREE_CHAT-only 첫 call은 기존 owner history와 prior-call archive 경계 때문에 `CHAPTER_LOCKED`다. 저작 readiness를 사용자별 runtime eligibility로 표현하지 않는다.
- ADR-0017의 deploy seed slot 생성 설명과 현재 backoffice 생성 API의 slot 발급 동작은 계속 충돌한다. 별도 권위 결정 전까지 어느 writer도 제거하지 않았으며, raw conflict 기록을 추가했다.

## 2026-09-07 — 인덱스 설명 언어 정책 명확화

- 영어 frontmatter `description`과 한글 인덱스 설명의 관계를 직역 복사가 아니라 충실한 의미 재사용으로 명확히 했다. 원문 설명의 의미가 바뀌면 한글 설명도 같은 변경에서 함께 갱신한다.
- catalog maintenance는 기존 한글 설명을 보존하며, 현재 raw index의 chat slot authority 행은 영어 metadata와 의미가 일치하므로 바꾸지 않았다. ADR-0017의 slot writer 충돌도 그대로 유지했다.

## 2026-09-07 — Durable Finalization

- 사용자가 선택한 추천 범위를 [raw source](raw/2026-09-07-durable-call-finalization.md)에 기록하고 [ADR-0017](decisions/ADR-0020-conversation-progression-ownership.md)에 합성했다.
- 메모리 예약과 정산 outbox에 관한 기존 문장을 현재 결정에 맞췄다. api-svc의 영속 pull 작업, 통화와 run의 내부 연결, DB 시각과 lease, 명시적 종료와 자동 정산의 구분을 명시했다.
- 공개 iOS 완료 계약과 미연결 통화의 처리 한계를 기록하고, migration 059에 해당하는 스키마·ERD·API 문서를 갱신했다. ADR은 변경 검토를 위해 draft로 전환했다.
- 문서 검증에서 기존 raw 문서의 로컬 임시 task-brief 링크가 끊어진 것을 확인하여, 동일 작업의 저장된 계획 문서로 연결을 고쳤다. 과거 원문 본문은 유지했다.

## 2026-09-07 — Durable finalization main integration

- 최신 main의 voice-svc 오프닝 UUID 해석과 영속 정산 작업자를 같은 lifespan에 통합했다. REST 연결이 준비된 뒤 두 기능을 배선하고, 종료할 때 작업자를 먼저 멈춘 다음 연결과 DB 자원을 정리한다.
- raw metadata 링크는 main에서 이미 완료한 삭제를 유지했다. 위 Durable Finalization 기록의 대체 링크 추가는 통합 결과에 포함하지 않았으며 원문 본문은 보존했다.

## 2026-09-08 — Character voice mapping moved to character.voice_id (060)

- 사용자 결정을 [raw source](raw/2026-09-08-character-voice-id-uuid.md)에 기록하고 [ADR-0018](decisions/ADR-0018-character-voice-id-uuid.md)로 합성했다. api-svc `voice` 표를 지우고 `character.voice_id`가 voice-svc Voice UUID를 직접 든다(nullable = 자막 폴백, FK 없음).
- 세션 오픈 본문의 키를 `voiceSet`에서 `voiceId`로 바꿨다. chat-svc가 두 이름을 먼저 받고, api-svc 배포 뒤 폴백을 지우는 순서를 ADR에 적었다.
- `docs/erd.html`·`docs/erd-diagram.html`에서 `voice` 표를 지우고 `character.voice_id`를 UUID로 고쳤다. `docs/schema.sql`은 009 시점에 멈춘 참조 문서라 손대지 않았다. 시드 번들은 `character` 블록에 UUID 문자열을 싣는다.

## 2026-09-08 — Legacy Persona Loader Cleanup

- 사용자 승인에 따라 미사용 파일 로더를 제거하고 JSON을 테스트 fixture로 이동했다.
- ADR-0008에 현재 DB 기반 생성과 과거 파일 기반 설명의 차이를 명시했다.
- 근거: [정리 기록](raw/2026-09-08-legacy-persona-loader-cleanup.md).

## 2026-09-08 — Stage Consolidation

- 사용자 결정을 raw로 기록하고 ADR-0019에 합성했다. 025의 DB·ORM 드리프트와 기존 chapter 중심 통합 제안을 정정했다. 단계 통합·UUID 보존·외부 계약 경계·점검 복구 절차를 기록했다.
## 2026-09-09 — 포트원 V2 PG 이전과 다날 본인인증 합성

- 포트원 CS 안내(KG이니시스 심사에 테스트모드 설정 필요)와 사용자 결정(결제 전면 이전·다날 본인인증)을 `raw/2026-09-09-portone-pg-migration.md` 에 캡처하고 ADR-0021 로 합성했다.
- 읽은 것: `index.md` Task Routing, `ADR-0006`(계층·커밋 위치), `policy.md`. 결제 관련 기존 wiki 문서는 없어 충돌 없음.
- 갱신한 것: `decisions/index.md`·`raw/index.md`·`index.md`(결제 라우팅 행 추가).
- 남긴 충돌 기록: 결제 서비스가 서비스 계층에서 `db.commit()` 을 부르는 것은 ADR-0006 의 "커밋은 요청 경계에서" 와 어긋난다. moderation 건과 같은 종류의 편차이며 ADR-0021 의 Accepted Downsides 에 근거와 함께 명시했다.
- 검증 못 한 것: 다날 본인인증은 테스트모드가 없어 계약 전 검증 불가. `052`·`054` 마이그레이션의 Postgres 왕복도 미실행(로컬 Postgres 미기동) — 모델↔마이그레이션 컬럼 대조까지만 했다.
# 2026-09-18 — Atomic credit commerce and free-credit lifecycle

- 상품·상품-쇼츠 연결·구매 snapshot·회원 쇼츠 권한·lot movement를 migration 082로 추가했다.
- 구매는 wallet 잠금 아래 가격 버전 검증, 무료 만료 반영, 무료 우선/만료 임박순 차감,
  구매·권한 부여를 한 transaction으로 커밋한다. 회원 범위 `Idempotency-Key`가 재시도를
  같은 구매로 수렴시킨다.
- paid 쇼츠는 활성 권한이 없으면 원본 URL과 variants를 숨긴다. 기존 paid 쇼츠는
  migration에서 1편짜리 legacy 상품으로 승격한다.
- product/product_shorts는 콘텐츠 seed export/load에 포함하고, 회원 구매·권한·lot
  movement는 개인정보/런타임 원장이라 seed에서 제외했다.
- 무료 크레딧 환불은 원래 lot과 만료일을 보존하고, 환불 시 이미 만료된 무료 몫은
  복원하지 않는다. 공개 자동 환불 라우트는 정책 확정 전 열지 않았다.
- 근거를 raw source에 캡처하고 ADR-0022와 Credit Commerce Domain으로 합성했다.
- 검증: 비마이그레이션 전체 1,717건 통과(샌드박스 TCP bind 실패 1건은 권한 허용
  재실행에서 통과), PostgreSQL migration 전체 60건 통과.
# 2026-09-19 — Dev metadata DB가 공략도 마이그레이션 체인을 건너뛴 사건 수리

- 결제 브랜치의 DAG 사본에는 `080_retire_relationship_axes`·`081_member_character_affinity`가
  없어 dev metadata DB가 결제 체인만 적용하고 `082_credit_commerce`로 stamp 됐다. 머지 뒤 DAG는
  재배선됐지만 head가 여전히 082라 `alembic upgrade head`는 no-op로 끝났고, DB는 옛 4축을 남긴
  채 원장 컬럼을 놓쳤다. 배포된 모델과 어긋나 `member_character` 읽기가 전부 UndefinedColumn
  500이었고 migrate job 재실행으로도 낫지 않았다.
- 멱등 repair 리비전 `083_repair_affinity_ledger`(down_revision = `082_credit_commerce`)로
  복원한다 — 정상 체인 DB에서는 no-op, 누락 DB에서는 옛 4축·`chat_run_finalization.affinity_base`를
  지우고 원장 컬럼 5개를 세운다. `alembic downgrade`는 결제 테이블을 지우므로 되돌림 경로로 쓰지
  않는다.
- 검증: metadata DB에서 수리 SQL을 트랜잭션 안에서 실행 후 rollback으로 원장 컬럼 타입·default와
  원상 복원을 확인, `tests/migrations/test_clean_rollout_chain.py` 체인 단언을 083으로 갱신(6건
  통과), ruff 통과. repair 시나리오 테스트(`tests/migrations/test_repair_affinity_ledger_migration.py`)
  추가 — 로컬 PostgreSQL이 없어 `MIGRATION_TEST_DATABASE_URL`이 있는 통합 환경(CI)에서 돈다.
- 근거를 raw source에 캡처했다(`raw/2026-09-19-dev-metadata-affinity-chain-drift.md`).
# 2026-09-21 — Binary content audience access

- 사용자 결정에 따라 캐릭터 콘텐츠 등급을 `ALL`·`ADULT` 두 종류로 고정했다. 설정 나이
  `character.age`는 판정에서 제외하고, 검증된 `member_identity.birth_date`로만 성인 여부를 계산한다.
- migration 084와 공통 접근 정책을 추가해 목록·상세·미디어·채팅·통화·구매에 같은 규칙을 적용했다.
- 연령 자격과 유료 entitlement는 독립 조건으로 유지했다. CDN URL 유출은 아직 회수하지 못하는
  알려진 한계로 기록했다.
- 근거를 raw source에 캡처하고 Content Access Domain으로 합성했다.

## 2026-09-22 — Account Content Locale

- [ADR-0023](decisions/ADR-0023-account-content-locale.md)에 계정 콘텐츠 언어 저장과 기존 UI 언어 설정의 공존을 기록했다.

## 2026-09-23 — Japanese UI Locale

- 사용자 요청에 따라 `preferred_locale`에 `ja-JP`를 추가하고 웹·iOS·Android의 회원가입 및 설정에서 일본어 UI를 선택할 수 있도록 확장했다.
- [ADR-0023](decisions/ADR-0023-account-content-locale.md)과 ERD·DDL 문서를 실제 허용값에 맞췄다.
- 일본어 약관 원문은 아직 발행되지 않았으므로 한국어 약관으로 묵시 대체하지 않고 동의를 차단한다.

## 2026-09-22 — Resumable video call (ADR-0024)

- 사용자 결정을 [raw source](raw/2026-09-22-resumable-call.md)에 기록하고 [ADR-0024](decisions/ADR-0024-resumable-call.md)으로 합성했다. 2026-08-31 "재진입은 새 도전"과 2026-09-07 "이어하기 미추가"를 대체한다. 설계 `docs/superpowers/specs/2026-09-22-resumable-call-design.md`, 계획 `docs/superpowers/plans/2026-09-22-resumable-call.md`.
- `start_call`이 살아 있는 run 의 통화를 그대로 돌려주고 `resumed`를 싣는다. `POST /calls/{id}/leave`, `GET /calls/{id}`(run 세션·전사), `ConversationRow.active_call`, 오프닝 `409 OPENING_ALREADY_PLAYED`를 추가했다. 스키마 변경 없음. `tests/test_non_resumable_call_contract.py`를 `tests/test_resumable_call_contract.py`로 교체했다.
- chat-svc 는 바꾸지 않았다. 클라이언트(이탈 시 `/leave`, `resumed` 처리)는 후속이다.


## 2026-09-23 — Resumable Call Follow-up

- [추가 승인](raw/2026-09-22-resumable-call.md)에 따라 묶인 run의 조회 실패 시 새 run을 열지 않도록 보호하고, 반복 확인된 `RUN_NOT_FOUND`는 기록을 보존한 채 작업과 통화를 종료하도록 [ADR-0024](decisions/ADR-0024-resumable-call.md)을 보완했다.
- 종료 요청이 접수된 소실 run도 `409 CALL_RUN_CLOSED`로 수렴하며 정산 결과·단계를 만들지 않는다. DB 시각·lease 검증·정상 조회 후 누적 관찰 초기화를 명시했다. 게스트 마지막 허용 통화의 재진입도 기존 횟수 안에서 허용한다.

## 2026-09-30 — Pre-registration Offer Window

- 사용자 요청을 [raw source](raw/2026-09-30-preregister-offer.md)에 기록하고 [Credit Commerce Domain](domains/credit-commerce.md)에 `Credit Packages And Offer Windows` 절로 합성했다.
- migration 100 으로 `credit_package.offer_code`, `app_preregistration`, 특가 상품 네 줄, 꺼진 스위치 `promo.preregister.enabled`를 넣었다. `GET /credits/offers/{offer_code}`와 `POST /preregistrations`를 추가했고 결제 준비는 닫힌 창의 상품을 `409 OFFER_NOT_AVAILABLE`로 거절한다.
- 개인정보처리방침에 사전신청 연락처 수집이 아직 없다. 스위치를 켜기 전에 개정해야 한다.
- 같은 날 사전신청 알림 웹훅과 사전신청 보너스 크레딧(`promo.preregister.bonus_credits`, `POST /preregistrations/bonus`)을 더했다. 아직 배포 전이라 migration 100 을 고쳐 넣었다.
- 보너스 지급 조건을 "신청한 휴대폰 번호로 본인인증"으로 바꿨다. `POST /preregistrations/bonus` 와 `claim_token` 을 걷고 `contact_phone` 을 두었다.

## 2026-10-02 — Paid Credit Expiry

- KG이니시스의 포인트 충전 입점조건과 사용자의 진행 결정을 [raw source](raw/2026-10-02-paid-credit-expiry.md)에 기록하고 [Credit Commerce Domain](domains/credit-commerce.md)의 `Credit Expiry Lifecycle` 절로 합성했다.
- migration 103 으로 `credit.paid_expire_months`(12)를 넣었다. 결제 확정이 유상 lot 에 달력 기준 만료일을 기록하고, 만료 정산과 콘텐츠 구매 환불이 유상 lot 의 만료도 본다. 기존 유상 lot 은 건드리지 않는다.
- `GET /members/me/payments` 가 `paid_amount`, `free_amount`, `created_at`, `expires_at` 을 낸다.
- 이용약관 제8조 2항 문구는 아직 고치지 않았다. 약관 재게시 때 함께 고친다.

## 2026-10-04 — Item Rating Disclosure And Exclusive Gallery Posts

- [Content Access Domain](domains/content-access.md)에 `Item Rating On Web Lists`, `Shorts And Gallery Are The Same Content` 절을 더했다.
- 목록 응답의 `audience_rating` 을 항목·캐릭터 중 센 쪽으로 고치고, 인증 성인이 아니면 `ADULT` 항목의 원본 주소를 주지 않게 했다. 웹이 항목 단위 성인 편을 흐리지 못하던 결함이다.
- 게시글의 "너에게만" 여부와 잠금을 같은 미디어의 유료 숏츠에서 읽는다. 스키마 변경은 없다.
## 2026-10-02 — Interactive Stage Prelude

- 기존 스토리 구현 승인과 새 캐릭터 직장 롤플레잉 요구를 [raw source](raw/2026-10-02-interactive-stage-story.md)에 기록하고 [ADR-0028](decisions/ADR-0028-interactive-stage-story.md)으로 합성했다.
- 106(작업 브랜치에서는 103)과 API 필드, 기존 열다섯 단계 입력 번들, 백업 필수 입력 및 검증을 추가했다. 운영 적용 없이 격리 브랜치에서 검증했다.
- DDL·ERD에 기존 088 패널 표 누락과 이번 확장 내용을 함께 기록했다.

### Opening Flow Restoration

- 사용자 지적에 따라 표지·도입 두 장을 별도 화면으로 복원하고 presentation 계약을 추가했다. 숨겨진 피드의 진행 중단과 표지까지 돌아가도 선택을 보존하는 동작을 검증한다.
- 실제 WEB 미리보기에서 첫 인사 예시까지 연결하고 15개 단계의 화면별 자료를 작성한다. 운영 변경은 수행하지 않는다.

## 2026-10-04 — Profile Card, Content Locale, Yoon Chaerin

- 사용자 지시를 [raw source](raw/2026-10-04-profile-card-and-content-locale.md)에 기록하고 [ADR-0029](decisions/ADR-0029-character-profile-card-and-content-locale.md)로 합성했다. [ADR-0028](decisions/ADR-0028-interactive-stage-story.md)에는 배포 잡 적용과 사진 대기 단계를 더했다.
- 다른 작업 브랜치에 있던 만남 전 이야기 구현을 main 위로 옮기고 리비전을 106으로 다시 매겼다.
- 107로 패널에 `locale` 을, 108로 `character_profile_card` 를, 109로 윤채린과 단계 세 개를 넣었다. 윤채린은 내린 채다.
- `GET /characters/{id}` 가 `locale` 쿼리와 프로필 카드 항목·`tmi_items`·`content_locale` 을 낸다.
- 배포 잡의 `scripts.load_stage_intro_panels` 가 `data/approved_stage_stories.json` 과 `data/character_profile_cards.json` 을 적재한다. 영어·일본어 번역문은 아직 없다.

## 2026-10-04 — Call Clip Sets via Deploy Job

- 사용자 지시를 [raw source](raw/2026-10-04-call-clip-sets-via-deploy-job.md)에 기록하고 [ADR-0030](decisions/ADR-0030-call-clip-sets-via-deploy-job.md)으로 합성했다.
- 배포 잡 `call-clips`(`scripts/load_call_clips.py`)와 빈 목록 `data/call_clips.json` 을 더했다. 이미지에 묶음을 싣는다.
- 감정 분류에 새 감정 20종과 강한 버전 3종을 더하고, 변형 번호를 떼게 했다. 실패 때 보수 규칙에도 새 이름을 더했다.
- 110으로 `character_clip.use_when`·`pick_role` 을 더했다. 세트·캐릭터마다 다른 선택 문구와 역할을 클립 행에 두고, 비면 코드의 공용 판정으로 떨어진다.

## 2026-10-07 — Store In-app Purchase

- 사용자 지시를 [raw source](raw/2026-10-07-store-in-app-purchase.md)에 기록하고 [ADR-0031](decisions/ADR-0031-store-in-app-purchase.md)로 합성했다. [Credit Commerce Domain](domains/credit-commerce.md)에 인앱결제 절을 더했다.
- 118로 `payment` 에 스토어 칸 셋, `payment.iap_enabled`(false)·`iap.products`, 판매 꺼진 패키지 201~204 를 넣었다.

## 2026-10-07 — Overseas Free Access

- 사용자 지시를 [raw source](raw/2026-10-07-overseas-free.md)에 기록하고 [Credit Commerce Domain](domains/credit-commerce.md)에 해외 무료 절을 더했다.
- 121로 `pricing.overseas_free`(true)를 넣었다. 판정은 `app/services/pricing.py` 의 `viewer_pays_nothing()` 이다.

## 2026-10-07 — Gym Trainer Character Registration

- [사용자 요청](raw/2026-10-07-gym-trainer-registration.md)에 따라 한지우를 기존 109·116의 api-svc 등록 방식으로 추가했다. 이후 사용자 정정에 따라 직업을 헬스장 인포 알바로 바꾸고, 등록 상담·운동 중 눈맞춤·퇴근길 우연한 만남으로 이야기와 프로필을 함께 수정했다. 프로필 카드와 TMI, 도입·선택·도착을 포함한 이야기 3단계를 저작했다.
- 자산과 chat-svc 발행이 없어 비활성으로 둔다. 사진은 9컷의 제작 시점만 기록했다. 온보딩 문서와 등록 마이그레이션의 슬롯 발급 경로 차이는 작업 기록에 명시했다.

- 같은 캐릭터의 후속 장면 정정으로 2단계는 스트레칭 제안, 3단계는 마감 후 먼저 이름을 불러 말 거는 장면으로 바꿨다. 1단계와 UID는 보존하고 소개·TMI·목표·사진 메모를 함께 맞췄다.

- 사용자 지정 대표 사진과 1·2단계 대표 사진 원본을 보관하고, 실제 DB id를 조회해 미디어 슬롯에 연결하는 handle 폴더 경로를 추가했다. 복장·자세를 도착 장면에 맞췄으며, 추가 이야기 사진 3컷과 단계 대표 사진을 구분했다.

- 3단계 후속 정정: 퇴근하는 지우를 내가 출입구 옆 벤치에 잠깐 앉히고, “왜 불렀어요? 할 말 있어요?”로 시작한다. 제작 오프닝과 실제 chat-svc 발행 여부를 분리해 기록했다.

- 사용자 지정 3단계 사진까지 네 미디어 자리를 연결했다. 흰 집업·실내 운동 벤치·턱을 괸 자세로 3단계 장면을 맞추고, 불러 앉힌 뒤 이유를 묻는 오프닝을 유지했다.

- 1단계 실패·성공 영상은 결과 슬롯에 등록하고 오프닝 원본은 후속 재생 연결용으로 보관했다. 사용자가 영상 생성 준비용 dev 배포를 요청하여 최신 힌디어 migration 뒤에 `126_register_han_jiwoo`를 배치했다.

- 사용자 지정 2단계 성공·실패 영상의 역할을 같은 [raw source](raw/2026-10-07-gym-trainer-registration.md)에 기록하고, 원본 해시를 보존해 배포 잡의 단계별 결과 슬롯에 추가했다.


## 2026-10-15 Android QA Feed Localization

- 사용자 요청에 따라 탐색 공개 신상과 숏츠 이름에 기존 언어별 프로필 카드를 연결했다. [원문 근거](raw/2026-10-15-android-qa-feed-localization.md)를 기록하고 [ADR-0029](decisions/ADR-0029-character-profile-card-and-content-locale.md)에 폴백·언어 우선순위·인가 보존을 반영했다.
- 탐색·숏츠·프로필 관련 테스트 77개가 통과했다. 운영 서버 배포는 수행하지 않았다.

## 2026-10-21 — Call Credit Billing

- 대표 지시와 세 클라이언트 공통 계약을 [raw source](raw/2026-10-21-call-credit-billing.md)에 기록하고 [Credit Commerce Domain](domains/credit-commerce.md)에 통화 크레딧·가입 보너스 절과 특별행동 잠금 규칙을 반영했다.
- migration 147 로 `video_chatting.billed_until`·`billed_minutes`, `member_attendance` 표, 공개 설정 여덟 행을 넣는다. 운영 DB 적용·배포는 하지 않았다.
- 같은 날 MY 탭 출석 보상을 더해 Credit Commerce Domain 에 출석 절을 반영했다.

## 2026-10-29 — Morning Call Eligibility per Device Platform

- 구조 점검 F24 결정을 [raw source](raw/2026-10-29-morning-call-device-platform.md)에 기록하고 [Morning Call Domain](domains/morning-call.md) Invariants 와 [Content Access](domains/content-access.md) Android Switch 절에 반영했다.
- 워커가 기기마다 기기 플랫폼·계정 성인 확인 국가로 자격을 판정하고, 목록이 `available_on_device` 를 싣는다. 마이그레이션 없음. 운영 배포는 하지 않았다.

## 2026-10-30 — Private Clips Excluded from Call Clips

- 구조 점검 F14 ① 선행 수정. 사용자 결정: 여자친구 조건은 특별행동을 명시적으로 조회·구매할 때(`/special-clips`)만 걸고, 자동 묶음(`/call-clips`)에는 걸지 않는다.
- 다만 private 탭은 여자친구여도 한 편씩 사는 상품이라 `access_tier` 가 `free` 여도 `/call-clips` 에서 뺀다. [ADR-0014](decisions/ADR-0014-character-clip-asset-placement.md), [Content Access](domains/content-access.md), [Credit Commerce](domains/credit-commerce.md)의 해당 문장을 맞췄다. 마이그레이션 없음. 운영 배포는 하지 않았다.

## 2026-10-30 — Call Clip Stage Capped to Opened Stage

- 구조 점검 F14 ② 선행 수정. 통화 클립 조회 세 곳이 요청 단계를 회원에게 열린 단계로 내린다. 열린 단계 판정을 캐릭터 상세와 한 함수로 모았다([ADR-0016](decisions/ADR-0016-clip-stage-sets.md) §3).
- iOS 의 `/call-clips` 호출이 토큰을 붙이지 않던 것을 frontend 에서 함께 고쳤다. 그 수정 전 iOS 빌드는 업데이트할 때까지 통화 클립을 1단계로 받는다(사용자 결정으로 함께 병합). 마이그레이션 없음. 운영 배포는 하지 않았다.
