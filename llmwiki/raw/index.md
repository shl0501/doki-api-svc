---
schema_version: "llmwiki-1.0"
type: "index"
title: "Raw Sources"
description: "Catalog of raw source notes used to synthesize backend2 LLMWiki knowledge"
status: "current"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-07-09-backend2-reconstruction-and-phase-a.md"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-11-16"
---
# Raw Sources

이 catalog는 LLMWiki 합성 지식의 원문 근거를 가리킨다. `raw/` 문서는 현재 사실의 source of truth가 아니라, wiki 문서가 어떤 입력에서 만들어졌는지 추적하는 evidence layer다.

## Sources

| Source | 설명 |
|---|---|
| [Legacy UI and Content Access Rollback](2026-11-16-legacy-ui-content-access.md) | 신규 회원 콘텐츠 분기·안드로이드 새 화면 원복과 콘텐츠 본인인증 요구 해제 요청 |
| [Admin Normal Calls](2026-11-13-admin-normal-calls.md) | 관리자 일반 통화 직통과 별도 시연 캐릭터 보존 요청 |
| [backend2 reconstruction and Phase A session](2026-07-09-backend2-reconstruction-and-phase-a.md) | backend2 재구축·ERD v2·로그인 영속화·Phase A CRUD API 결정의 원문 근거이며 ADR-0001~0004로 합성됨 |
| [Chat v1.1 bubble split Task 1 intent](2026-07-15-chat-v1-1-bubble-split-task-1.md) | LLM 응답 세그먼트 저장과 `replies[]` 응답 계약 전환의 구현 의도 |
| [Chat v1 Android-Backend Character Handle Contract Gap](2026-07-15-chat-v1-handle-contract-gap.md) | 안드로이드 표시명 lowercase를 핸들로 쓰는 크로스레포 커플링 — 두 번째 캐릭터 전 해소 필요 |
| [Task 7 Production Debug Gate Review Constraint](2026-07-15-task-7-debug-gate-review.md) | Task 7 conversation dev 폴백의 운영 보안 게이트와 회귀 테스트 요구를 기록한 review constraint |
| [Chat slot authority contradiction and integrated readiness boundary](2026-09-07-chat-slot-authority-and-readiness-reconciliation.md) | slot 생성 writer에 관한 backoffice와 ADR-0017의 충돌, flexible authoring, current-catalog readiness, 두 schema head와 FREE_CHAT-only runtime 경계를 기록한 근거다. |
| [Durable Call Finalization Scope](2026-09-07-durable-call-finalization.md) | 기존 iOS 완료 계약을 유지하는 영속 정산 범위와 동시성 제약을 ADR-0017에 반영했다. |
| [Authored opening audio moved to voice-svc ownership; audioRef becomes an opening asset UUID](2026-09-07-opening-audio-voice-svc-uuid.md) | 저작 오프닝 mp3를 voice-svc `opening_assets` 소유·`voice-svc/public/openings/<uuid>.mp3` CDN 공개로 옮기고 `audioRef` UUID를 api-svc가 voice-svc로 풀기로 한 결정(ADR-0007 합성) |
| [Opening audio is produced by the regular TTS pipeline and published; chat-svc names the reference openingAssetId](2026-09-07-opening-synthesis-publish-and-opening-asset-id.md) | D2 후속: 오프닝 mp3를 voice-svc 일반 합성 파이프라인(`POST /tts/openings`)으로 만들고 backoffice publish로 발행, `opening_assets`는 발행 기록으로 축소, chat-svc 참조 이름 `audioRef`→`openingAssetId`(api-svc는 전환기 두 이름 읽기) |
| [API Shared Capacity and Finalization Runner](2026-09-08-api-shared-capacity.md) | 공유 HTTP 예약분, 정산 실행 경로, 제공자 제한과 모바일 오류 계약의 보존 범위를 기록했다. |
| [Drop the api-svc voice table; character.voice_id stores the voice-svc Voice UUID](2026-09-08-character-voice-id-uuid.md) | 1:1 자리표시자 `voice` 표와 레거시 `voice_set` 컬럼을 은퇴시키고 voice-svc Voice UUID를 `character.voice_id`(nullable=자막 폴백)에 직접 두며, chat-svc 세션 pin 키를 `voiceSet`→`voiceId`로 바꾼 사용자 결정(ADR-0018 합성) |
| [Chat History Retrieval Simplification](2026-09-08-chat-history-retrieval-simplification.md) | 새 본문은 Chat에서 조회하고 API에는 이력 참조만 유지하는 선택과 기존 데이터·정산 계약의 보존 범위를 기록했다. |
| [Legacy Persona Loader Cleanup](2026-09-08-legacy-persona-loader-cleanup.md) | 이 raw 문서는 `ingested` 상태다. |
| [Stage and Chapter Business Identity](2026-09-08-stage-consolidation.md) | stage와 chapter의 동일성, stage 기준 통합 및 점검 전환에 대한 사용자 결정. |
| [Chat-Owned Lifecycle Execution](2026-09-09-chat-owned-lifecycle-execution.md) | 이 raw 문서는 `pending` 상태다. |
| [Durable Chat Stream Reconciliation and Backlog Capacity](2026-09-09-chat-stream-reconciliation-capacity.md) | 미완료 Chat 참조의 영속 스케줄·회원과 캐릭터별 적체 상한·신뢰된 오류 경계 및 로컬 부하 검증 한계를 기록했다. |
| [PortOne PG migration and Danal identity verification](2026-09-09-portone-pg-migration.md) | 나이스페이 직연동 철수와 포트원 V2 전면 이전, 다날 휴대폰 본인인증 추가의 원문 근거이며 ADR-0021 로 합성됨 |
| [API Process Role Separation](2026-09-10-api-process-roles.md) | HTTP 관찰자와 durable control 소비자의 역할 및 총량 검증 경계를 ADR-0017에 합성했다. |
| [Client-side call speaker mute and turn voice replay relayed from voice-svc stored assets](2026-09-10-call-speaker-toggle-and-voice-replay.md) | 스피커 토글은 클라이언트 음소거 전용이고 서버 합성은 그대로 두며, 커밋된 스트림 턴은 signed URL 없이 voice-svc 저장 자산을 호출자 Bearer 아래 `audio/wav` 로 중계해 다시 듣는 결정(CONTRACT-0003·CONTRACT-0001 합성) |
| [Character voice_id authority after seeding and retire guard direction](2026-09-11-character-voice-authority-and-retire-guard.md) | 시드 번들은 새 캐릭터의 처음 `voice_id`만 싣고 이후 정본은 api-svc DB이며, Voice UUID는 백오피스 voice-svc가 발급하고, 사용 중인 Voice의 retire를 막기로 한(미구현) 사용자 결정(ADR-0018·CONTRACT-0003 합성) |
| [Voice usage lookup contract for the backoffice voice-svc retire guard](2026-09-11-voice-character-lookup-contract.md) | backoffice api-svc `GET /api/v1/admin/voices/{voice_id}/characters`가 그 Voice UUID를 쓰는 캐릭터를 활성 여부와 무관하게 돌려주고, 목록이 비어 있지 않거나 호출이 실패하면 백오피스 voice-svc가 retire를 막는 사용자 승인 계약(ADR-0018 합성) |
| [Voice retire guard race between usage lookup and retire accepted as a known limitation](2026-09-11-voice-retire-guard-race-accepted.md) | 사용처 조회와 retire 사이 잠금이 없어 생기는 경합 창을 알려진 한계로 감수한 사용자 결정과, 조회 경로가 backoffice 로컬 `main`(`c9dae1b`)에 들어간 사실(ADR-0018 합성) |
| [Schema review fixes: one room per member-character pair, drop member_character.affinity_base, constrain video_chatting.status](2026-09-14-schema-review-fixes-room-unique-affinity-status.md) | 심층 스키마 리뷰 지적 1·3·4를 구현한 근거다. `chatting_room`의 `(member_id, character_id)` 유일성, 죽은 `member_character.affinity_base`와 `start_run`·`settle_run` 제거, `video_chatting.status`의 `NOT NULL`과 CHECK 강제를 migration 077–079로 반영했다. |
| [The authored first line reaches the app over the voice line like every turn; the CDN mp3 chain is retired](2026-09-17-opening-voice-over-the-line.md) | 저작 첫 마디도 다른 턴처럼 voice-svc 발화 발행으로 회선에 나가고, voice-svc 가 (voice_id, 문장) 으로 발행본을 찾아 합성 대신 흘린다. api-svc 의 openingAssetId→CDN audioUrl 해석과 mp3·seed 잡 폐지. |
| [Credit commerce, entitlements, and expiring free credit](2026-09-18-credit-commerce-and-free-credit.md) | 서버 상품 가격, lot 단위 무료 우선 소비·만료·환불, 멱등 콘텐츠 구매와 paid 쇼츠 권한을 ADR-0022와 credit domain에 합성한 근거다. |
| [Durable payment preparation and receipt email outbox](2026-09-18-payment-preparation-outbox.md) | PortOne 사전등록 전 상태 커밋, 회원별 멱등성, 결제·크레딧·메일 outbox의 원자적 기록과 lease worker 결정을 ADR-0021에 합성한 근거다. |
| [Retire relationship axes and run baseline plumbing](2026-09-18-retire-relationship-axes.md) | Task 1 이후 쓰이지 않던 쌍 단위 4축·갱신시각과 run 기준값을 migration 080으로 제거하고, `RunIdentity` 및 등록 빠른 경로에서 기준값 배관을 은퇴한 구현 기록이다. 과거 정산의 `axes` 기록과 wire 계약은 유지한다. |
| [Continuous Reply Suggestions](2026-09-20-reply-suggestions.md) | 매 확정 캐릭터 응답의 추천 발화를 chat-svc가 생성·저장하고 api-svc가 public 인증·turn 해석을 맡는 결정으로, CONTRACT-0004로 합성한 근거다. |
| [Binary content audience and verified-adult access](2026-09-21-binary-content-audience.md) | 캐릭터 콘텐츠를 `ALL`·`ADULT`로만 분류하고 검증된 회원 나이에 따라 노출·접근·구매를 다르게 하는 결정의 근거다. |
| [Account Content Locale Persistence](2026-09-22-account-content-locale.md) | 계정별 언어 기억과 새 대화에만 적용한다는 사용자 합의와 구현 범위를 기록했다. |
| [Resumable Video Call Decision](2026-09-22-resumable-call.md) | 이탈한 통화를 finalize·포기 전까지 같은 call_id·run 으로 이어가고, 이탈은 `/leave`, 오프닝 미재생, 기한 없음이라는 사용자 결정과 chat-svc 무변경 근거(ADR-0024 합성) |
| [Character voice per member language: character_voice bundle and character_voice_language rows](2026-09-23-character-voice-language.md) | 회원 언어별로 다른 voice-svc Voice를 쓰기 위해 캐릭터를 `character_voice` 묶음과 `character_voice_language` 행으로 옮기고, 계정 콘텐츠 언어(ADR-0023)가 Voice와 세션 `locale`을 고르며, 언어 행이 없으면 409로 거절하고, 09-22 voice-svc 다국어 설계를 폐기한 사용자 결정(ADR-0025 합성) |
| [Japanese UI locale support](2026-09-23-japanese-ui-locale.md) | 웹·iOS·Android의 일본어 UI 선택과 계정 동기화를 지원한다는 사용자 결정을 기록했다. |
| [Special clip paid and adult content flags](2026-09-23-special-clip-content-flags.md) | 신규·레거시 특별행동 영상별 유료·성인 표시를 DB에 저장하되, 구매 권한과 성인 접근 차단은 후속 범위로 둔 사용자 요청의 근거다. |
| [Special clip live classification audit](2026-09-25-special-clip-live-audit.md) | 094 배포 후 공개 API 감사에서 이서연 레거시 행동 12개가 DB 미분류로 남아 클라이언트 폴백에 의존한 사실과 095 `aegyo` 백필의 근거다. |
| [Special clip credit purchase and adult access enforcement](2026-09-25-special-clip-purchase-access.md) | 특별행동 `paid`·`ADULT`를 서버 URL 차단, 10크레딧 영구 해금 entitlement, 성인 선검사와 웹·iOS·Android 구매 흐름으로 연결한 결정의 근거다. |
| [Morning Call Backend Implementation](2026-09-27-morning-call.md) | 사용자가 승인한 반복 예약·PostgreSQL Outbox·전용 스케줄러와 발송 워커·멱등 수락 구현의 근거다. |
| [Hardcoded settings audit and the split between environment and database settings](2026-09-29-app-settings-store.md) | 하드코딩 설정값 전수조사 뒤 `DEBUG` 기본값을 닫힌 쪽으로 뒤집고, `app_config`를 공개 구분이 있고 코드 기본값이 없는 정책 저장소로 삼으며, 어떤 값을 env·DB·코드에 둘지 고른 사용자 결정의 근거다(ADR-0026 합성). |
| [Defects found during the settings audit and which ones the user chose to fix](2026-09-29-defects-found-in-settings-audit.md) | 유료 사진 해금이 크레딧을 빼지 않던 것, FCM 400 응답이 멀쩡한 토큰을 지우던 것, 동의 경로가 2월 29일에 예외를 내던 것의 원인과 수정, 그리고 재수신 경로가 스트림 스위치를 보지 않는 것이 의도한 동작이었다는 확인이다. |
| [Removal of the unreachable local chat generation path](2026-09-29-local-generation-removal.md) | 대사 생성이 chat-svc로 옮겨 간 뒤 도달할 수 없게 된 로컬 페르소나·플래너·프롬프트·LLM 완성 경로와 그 설정을 사용자 승인으로 지운 근거다(CONTRACT-0001·ADR-0008·ADR-0009 합성). |
| [Service name Ping, and the AI processor disclosure rebuilt from vendors actually called](2026-09-29-service-name-and-ai-processor-disclosure.md) | 서비스 이름을 Ping으로 하고 회사명 dokilabs와 나눈 결정, 개인정보처리방침의 AI 처리업체 목록을 실제로 이용자 데이터를 받는 업체의 선언 목록으로 바꾼 근거, 이용약관 v3·개인정보처리방침 v2 동결과 재동의의 근거다(ADR-0027 합성). |
| [App pre-registration window with a one-time credit offer](2026-09-30-preregister-offer.md) | 웹 사전신청 창과 그 창에서만 파는 크레딧 특가를 요청한 원문과, 맡겨진 범위에서 정한 노출 시점·1회 노출·24시간 결제 기한·동의·운영 스위치의 근거다(Credit Commerce Domain 합성). |
| [Approved Existing Stories and Occupational Roleplay](2026-10-02-interactive-stage-story.md) | 기존 이야기 구현 승인과 새 직업 캐릭터를 플레이어 역할이 있는 현장 롤플레잉으로 수정한 요청이다(ADR-0028 합성). |
| [One-year expiry on purchased credits for the KG Inicis point-charge terms](2026-10-02-paid-credit-expiry.md) | KG이니시스가 크레딧 충전을 포인트 충전 업종으로 분류하며 요구한 1년 사용기한과, 유상 lot 에 달력 기준 만료일을 넣되 이미 팔린 크레딧에는 소급하지 않기로 한 결정의 근거다(Credit Commerce Domain·ADR-0026 합성). |
| [Upload Call Clip Sets Like Shorts and Register the Emotion 51 Set](2026-10-04-call-clip-sets-via-deploy-job.md) | 통화 영상을 쇼츠처럼 레포·배포 잡으로 올리고 감정 51편 세트를 서버에 준비하라는 요청이다(ADR-0030 합성). |
| [Register Yoon Chaerin, Apply Stage Chats, Profile Card, and Locale-ready Content](2026-10-04-profile-card-and-content-locale.md) | 윤채린 등록, 여섯 명의 만남 전 이야기 적용, TMI 와 프로필 카드, 백엔드만으로 바뀌는 내용과 영어·일본어 지원 요청이다(ADR-0029 합성). |
| [Hindi UI Locale Support](2026-10-05-hindi-ui-locale.md) | 힌디어 화면 번역과 계정 언어 저장을 추가하는 요청이다. |
| [Hindi account and UI preferences with pinned session Voice](2026-10-07-hindi-locale.md) | 계정 콘텐츠 언어 hi와 UI 선호 언어 hi-IN을 최신 main에 통합하면서 언어별 Voice 거절, 세션 복구 고정값, 기존 migration 이력을 보존하도록 요청한 근거다. |
| [Overseas viewers use every credit-priced item for free](2026-10-07-overseas-free.md) | 해외 접속자는 크레딧이 드는 모든 것을 기록 없이 무료로 쓰고, 관계·성인 조건은 그대로 두며, 웹은 충전 진입점을 숨기는 사용자 결정의 근거다(Credit Commerce Domain 합성). |
| [Overseas visitors pay with PayPal through PortOne, priced in local currency](2026-10-07-overseas-paypal.md) | 접속 국가로 결제수단을 나누고(KR 카드, 해외 PayPal), 해외는 KCP 본인인증 없이 현지 통화 가격(app_config)으로 판다는 사용자 결정과 금액 단위 근거 |
| [App Store and Google Play consumable credit purchase contract](2026-10-07-store-in-app-purchase.md) | 앱 인앱결제(애플·구글) 지급·회수의 API 계약, 다섯 스토어 상품, 샌드박스 수용, 다른 회원 재사용 거절을 요청한 원문과 구현 중 정한 패키지 비율·노출 규칙의 근거다(ADR-0031·Credit Commerce Domain 합성). |
| [Apple purchase readiness and member-bound delivery](2026-10-09-apple-iap-readiness.md) | Apple 구매 전 서버 준비 확인, 회원과 거래 연결, 구매 크레딧 만료 제거와 미완료 거래 복구의 근거다. |
| [Character hashtags moved into the profile card table](2026-10-09-character-tags.md) | 캐릭터 해시태그를 언어별로 프로필 카드에 저장하고 탐색·프로필 응답에 한국어 폴백과 함께 싣도록 요청한 근거다(ADR-0029 합성). |
| [Per-turn camera observation pass-through](2026-10-09-turn-observation.md) | 사용자 턴의 온디바이스 관찰(계약 v1)을 api-svc 가 검증만 해서 chat-svc 로 넘기고 저장하지 않는다는 요청과 chat-svc 선배포 안전 근거 |
| [Google Play grants skipped the entry rules Apple already had](2026-10-29-iap-single-entry.md) | 2026-10-29 구조 점검 F03 ①②③ 에서 구글 지급이 스위치 순서·구매 회원 대조·게스트 막기를 갖지 않았던 원인과, 두 스토어의 입구 규칙을 서비스 하나로 모은 근거다. ADR-0031 에 합성했다. |
| [Payment preparation worker overwrote READY orders](2026-10-29-payment-prepare-single-entry.md) | 2026-10-29 구조 점검 F01 ① 에서 worker 가 요청 경로와 같은 주문에 사전등록을 따로 걸어 READY 를 덮어쓸 수 있던 원인과, 준비 입구를 요청 경로 하나로 모으고 임대·조건부 전이로 바꾼 근거다. ADR-0021 에 합성했다. |
| [Billing-key charge retries could charge twice](2026-10-29-billing-charge-single-order.md) | 2026-10-29 구조 점검 F02 ④ 에서 빌링키 결제가 요청마다 새 주문을 만들어 재시도가 두 번 청구될 수 있던 원인과, 멱등 키 하나에 주문 하나·첫 임대에서 한 번 호출·결과는 조회로 정하는 구조로 바꾼 근거다. ADR-0021 에 합성했다. |
| [Renaming the payment provider-call lease columns in four releases](2026-10-31-payment-provider-call-rename.md) | 2026-10-31 결제사 호출 칸 `prepare_*` 를 `provider_call_*` 로 바꾸기로 한 사용자 결정과, 배포 중 옛 릴리스가 새 스키마 위에서 같이 돌기 때문에 네 단계로 나눈 근거다. ADR-0021 에 합성했다. |
| [Payment confirmation race between webhook and complete](2026-10-13-payment-confirm-race.md) | 2026-10-13 dev 에서 웹훅 선착 뒤 `/complete` 가 낡은 객체로 결제를 자동 취소한 사고의 원인과, 조건부 UPDATE 전이·단일 확정 진입점·멱등 적립·outbox 보상 취소로 바꾼 근거다. ADR-0021 에 합성했다. |
| [Unified Account Locale Staged Implementation](2026-10-13-unified-account-locale-implementation.md) | 이 raw 문서는 `ingested` 상태다. |
| [Unified Account Locale PRD and Staged Column Removal](2026-10-13-unified-account-locale-prd-lld.md) | preferred locale 하나의 최종 저장, A 임시 호환·B/C 분리, 미선택/세션 보존, 안전한 보정·복구와 실제 Hindi 수용을 승인한 근거다. ADR-0023·0025·0029에 합성했다. |
| [Android QA feed localization](2026-10-15-android-qa-feed-localization.md) | 이 raw 문서는 `ingested` 상태다. |
| [Web Character Calls](2026-10-16-web-character-calls.md) | 웹에서 캐릭터 통화를 열어 달라는 요청과, 대화 생성이 꺼진 캐릭터는 추가 준비가 필요하다는 구현 근거다. |
| [Characters Registered by Migration Missing in a New Environment](2026-10-20-characters-missing-in-new-environment.md) | 이 raw 문서는 `ingested` 상태다. |
| [Android Identity-locked Adult Content and All Characters](2026-10-21-android-adult-content.md) | 이 raw 문서는 `ingested` 상태다. |
| [Call Credit Billing, Signup Bonus, and Girlfriend-only Special Actions](2026-10-21-call-credit-billing.md) | 스테이지 도전·여자친구 통화 분 과금, 가입 보너스, 여자친구 전용 특별행동과 private 가격, iOS private 스위치를 지시한 대표 요청과 세 클라이언트 공통 계약의 근거다(Credit Commerce Domain 합성). |
| [Chat Message Credit and Stage Retry Billing Check](2026-10-21-chat-message-credit.md) | 이 raw 문서는 `ingested` 상태다. |
| [In-app KCP Identity Verification](2026-10-21-in-app-identity-verification.md) | 이 raw 문서는 `ingested` 상태다. |
| [Morning Call Eligibility per Device Platform](2026-10-29-morning-call-device-platform.md) | 이 raw 문서는 `ingested` 상태다. |
| [Retire the Non-stream Chat Turn POST](2026-10-29-retire-non-stream-chat-send.md) | 이 raw 문서는 `ingested` 상태다. |
| [Stage Challenge Credit Is Not Refunded](2026-10-29-stage-challenge-no-refund.md) | 도전 값은 스테이지 시작의 값이라 답을 받지 못한 판도 돌려주지 않는다는 사용자 결정, 10-27 환불을 걷어 낸 근거다(Credit Commerce Domain 합성). |
| [Trade Party for Withdrawal Retention](2026-10-30-trade-party-withdrawal.md) | 거래 기록은 회원 대신 거래 당사자를 가리켜 탈퇴는 회원만 지우고, 남은 기록은 기록별 법정 기간이 지나면 파기한다는 사용자 결정이다(ADR-0034 합성). |
| [Call End Marker on Every Close](2026-10-30-call-end-marker-every-close.md) | `call_end` 마커는 「통화가 끝났다」는 기록이라 통화를 끝내는 일곱 길이 닫기 함수 하나를 지나 마커를 하나 남기고, 목록에서 지운 방은 시스템 마커로 되살아나지 않는다는 사용자 결정이다(ADR-0020·ADR-0003 합성). |
| [Deploy roles manifest contract (deploy/roles.yaml)](2026-08-31-deploy-roles-manifest-contract.md) | 태스크 정의 소유권 Terraform→CD 이관에서 api-svc가 갖게 된 `deploy/roles.yaml` 배포 계약의 결정 근거 |
| [chat-svc REST transport consolidated into ChatSvcRest with lifespan-shared client](2026-09-01-chat-svc-rest-transport-consolidation.md) | chat_svc.py의 흩어진 HTTP 호출부를 `ChatSvcRest`로 통합 — lifespan 별도 클라이언트·모듈 setter 주입·None-계약 유지 결정 |
| [models/video dissolved — catalog models to character/, session record to chatting/](2026-09-01-models-video-boundary.md) | models/video 해체 — 카탈로그 모델은 character/, 통화 세션 레코드는 chatting/으로 양 트리 동시 이동 |
| [Moderation router registration gap and service-level commit conflict](2026-09-01-moderation-router-registration.md) | moderation 라우터 등록 누락 수정과 서비스 내 `db.commit()` vs ADR-0006 충돌 기록 |
| [Non-streaming turn path is dead under inline generation](2026-09-10-nonstream-turn-dead-in-inline.md) | `POST /conversations/{id}/messages` 가 inline 배포에서 502 로 죽어 있다 — 스트림 경로만 살아 있고 앱은 그쪽을 쓴다 |
| [Dev metadata DB skipped the affinity migration chain](2026-09-19-dev-metadata-affinity-chain-drift.md) | 재배선 전 DAG 사본으로 dev metadata DB 가 `080_retire`·`081` 없이 `082_credit_commerce` 로 stamp 된 사건과 멱등 repair 리비전 `083_repair_affinity_ledger` 의 근거다. |
| [Gym Trainer Character Registration](2026-10-07-gym-trainer-registration.md) | 이 raw 문서는 `pending` 상태다. |
| [Server-compatible Unified Account Locale Plan](2026-10-12-unified-account-locale-plan.md) | 기존 앱·세션 고정값을 유지하면서 서버에서 계정 언어를 통합하는 계획을 요청한 근거다. 아직 구현 계약에 합성하지 않았다. |
- [Gym Trainer Character Registration](2026-10-07-gym-trainer-registration.md) — 헬스장 트레이너 한지우의 비활성 등록과 단계별 저작 요청.

| [Android QA feed localization](2026-10-15-android-qa-feed-localization.md) | 탐색 신상·숏츠 이름에 기존 프로필 번역을 적용하고 계정·접근 인가를 보존하는 QA 보완 근거 |
| [Characters Registered by Migration Missing in a New Environment](2026-10-20-characters-missing-in-new-environment.md) | prod 에 정다온이 없던 원인(빈 DB 에서 건너뛴 등록 마이그레이션, 그보다 앞선 시드 묶음)과 dev 를 복제하지 않고 배포 잡으로 등록하기로 한 결정 근거다. ADR-0033 에 합성했다. |
| [Hong Kong Cantonese account locale zh-HK and content locale yue](2026-11-03-hong-kong-cantonese-locale.md) | 홍콩 광둥어 계정 언어 zh-HK·콘텐츠 언어 yue 와 영어 약관 대체를 요청한 근거다(ADR-0023 합성). |

| [Monthly Subscriptions and Separate Daily Allowances](2026-11-04-monthly-subscriptions.md) | 월 구독의 별도 일일 쿼터, 구매 동의 및 기존 사용자 보호 요구를 보존한다. |
| [api-svc Structure Unification Decisions](2026-11-04-api-svc-structure-unification.md) | 구조 점검 축별 통일 방향·잠금 순서·남은 결정·축 하나 PR 하나 단위를 확정한 2026-11-04 사용자 결정 원문이다(ADR-0035 합성). |
| [Offerwall Reward Postback](2026-11-06-offerwall-postback.md) | 설정으로만 켜는 공급자 무관 오퍼월 포스트백, 회원 번호 식별자, 400 응답의 X10 예외를 정한 2026-11-06 근거다. |
