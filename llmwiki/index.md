---
schema_version: "llmwiki-1.0"
type: "index"
title: "LLMWiki Index"
description: "Root task-routing entrypoint for the backend2 LLMWiki"
status: "current"
owners:
  - "TBD"
tags:
  - "index"
  - "router"
related_docs:
  - "policy.md"
  - "decisions/index.md"
  - "domains/index.md"
  - "log.md"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-11-04"
---
# LLMWiki Index

backend2의 사람·LLM 공용 knowledge portal이다. 작업 의도에 맞는 문서만 골라 읽는다. 전체를 읽지 않는다.

## Task Routing

| 작업 의도 | 먼저 읽을 문서 |
|---|---|
| 모닝콜 예약·시간대·스케줄러·푸시 큐·수락 | [Morning Call Domain](domains/morning-call.md), `docs/morning-call.md` |
| 로그인·회원 식별·JWT·토큰·인가 변경 | [Auth Domain](domains/auth-domain.md), [ADR-0001](decisions/ADR-0001-member-identity-persistence.md), [ADR-0002](decisions/ADR-0002-hybrid-session-tokens.md) |
| 통화 이어하기·재진입·`/leave`·`GET /calls/{id}` | [ADR-0024 Resumable Video Call](decisions/ADR-0024-resumable-call.md) |
| 단일 계정 언어·기존 UI/콘텐츠 요청 호환·새 대화/Voice·A/B/C 전환 | [ADR-0023 Unified Account Locale](decisions/ADR-0023-account-content-locale.md), [ADR-0025 Character Voice per Member Language](decisions/ADR-0025-character-voice-language.md), [ADR-0029 Authored Content Locale](decisions/ADR-0029-character-profile-card-and-content-locale.md), [Unified Account Locale Runbook](../docs/runbooks/unified-account-locale.md) |
| 만남 전 이야기·선택지·사진·장소 도착 | [ADR-0028](decisions/ADR-0028-interactive-stage-story.md), `docs/stage-story-romance.md` |
| 통화 영상 세트 올리기·감정 클립 이름·옛 세트 내리기 | [ADR-0030](decisions/ADR-0030-call-clip-sets-via-deploy-job.md), image-pipeline `docs/emotion51-pipeline.md` |
| 프로필 카드·TMI·콘텐츠 언어별 신상과 패널 | [ADR-0029](decisions/ADR-0029-character-profile-card-and-content-locale.md), [ADR-0023](decisions/ADR-0023-account-content-locale.md) |
| 회원 탈퇴·거래 기록 보존·파기·거래 당사자(`party`) | [ADR-0034](decisions/ADR-0034-trade-party-and-withdrawal-retention.md), [Credit Commerce Domain](domains/credit-commerce.md) |
| 새 캐릭터 등록·새 환경에 캐릭터·미디어가 빠짐 | [ADR-0033](decisions/ADR-0033-character-registration-via-deploy-job.md), [ADR-0029](decisions/ADR-0029-character-profile-card-and-content-locale.md) |
| 스키마·마이그레이션·테이블 관계 | [ADR-0019](decisions/ADR-0019-stage-consolidation.md), [ADR-0003 ERD v2](decisions/ADR-0003-erd-v2-restructure.md), `docs/erd.html`, `docs/schema.sql` |
| 좋아요·팔로워·카운터 로직 | [ADR-0004 Denormalized Counters](decisions/ADR-0004-denormalized-counters.md) |
| 목록·페이지네이션·커서 | [ADR-0005 Opaque Cursor](decisions/ADR-0005-opaque-cursor.md) |
| 계층·서비스 경계·아키텍처·트랜잭션·에러 응답·잠금 순서·확장·축소 마이그레이션 | [ADR-0035 Layering and Use-case Rules](decisions/ADR-0035-api-svc-layering-and-usecase-rules.md)(draft, 목표 규칙 — 축마다 코드 반영 중), 지금 코드는 [ADR-0006 Pragmatic Layered](decisions/ADR-0006-pragmatic-layered.md) |
| 미디어 저장·S3 key·CDN·업로드 경로·미디어 주소 서명 | [ADR-0032 Signed Media URLs](decisions/ADR-0032-signed-media-urls-and-access-class-keys.md), [ADR-0007 S3 / CDN Media Key Structure](decisions/ADR-0007-s3-media-key-structure.md) |
| 미디어 태그·추천 매핑·프로필 슬롯(usage_type) | [ADR-0010 Media-level Tagging and Profile usage_type](decisions/ADR-0010-media-tagging-and-profile-usage.md) |
| 캐릭터 채팅 턴(`POST /conversations/{ref}/messages:stream`)·chat-svc 위임·은퇴한 비스트림 `POST /messages` | [ADR-0020](decisions/ADR-0020-conversation-progression-ownership.md), [CONTRACT-0001](contracts/CONTRACT-0001-conversation-send-message.md)(은퇴 기록). 로컬 페르소나·LLM 파이프라인은 지워졌다 — 경위는 [ADR-0008](decisions/ADR-0008-character-chat-port.md) |
| 통화 턴 카메라 관찰(`observation`) 검증·chat-svc 전달·비저장 | [CONTRACT-0005 Turn Observation](contracts/CONTRACT-0005-turn-observation.md) |
| 스트리밍 참조 복구·적체 상한·정산 용량 | [ADR-0020 Conversation Progression Ownership](decisions/ADR-0020-conversation-progression-ownership.md), `docs/api-capacity.md` |
| 캐릭터 음성 매핑·계정 언어별 Voice·통화 세션 `voiceId`/`locale`·voice-svc Voice UUID | [ADR-0025 Character Voice per Member Language](decisions/ADR-0025-character-voice-language.md), [ADR-0018](decisions/ADR-0018-character-voice-id-uuid.md)(대체됨, retire 가드 계약) |
| 통화 음성 다시 듣기·스피커 음소거 | [CONTRACT-0003](contracts/CONTRACT-0003-conversation-turn-voice-replay.md), [ADR-0025](decisions/ADR-0025-character-voice-language.md), [ADR-0007](decisions/ADR-0007-s3-media-key-structure.md) |
| API 표면 계약 확인 | `docs/api-spec.html`, `docs/implementation-status.html` |
| 결제·PG·빌링키·본인인증 변경 | [ADR-0021 PortOne Payment Integration](decisions/ADR-0021-portone-payment-integration.md) |
| 월 구독·일일 문자/통화 이용권·구독 구매 동의 | [Credit Commerce Domain](domains/credit-commerce.md), `docs/subscriptions.md` |
| 앱 인앱결제(App Store·Google Play) 검증·지급·환불 회수 | [ADR-0031 Store In-app Purchase](decisions/ADR-0031-store-in-app-purchase.md), [Credit Commerce Domain](domains/credit-commerce.md) |
| 성인 콘텐츠 등급·회원별 노출·접근·구매 인가 | [Content Access Domain](domains/content-access.md), [Auth Domain](domains/auth-domain.md) |
| 크레딧 소비·무료 크레딧 만료·상품·유료 콘텐츠 권한·통화 크레딧(도전·분 과금)·가입 보너스·특별행동 잠금 | [Credit Commerce Domain](domains/credit-commerce.md), [ADR-0022](decisions/ADR-0022-credit-commerce.md) |
| 설정 추가·변경(환경변수, `app_config` 정책 값, `.env.example`, `GET /app/config` 공개 범위) | [ADR-0026 Environment Settings versus Database Policy Settings](decisions/ADR-0026-app-settings-store.md) |
| 약관·개인정보처리방침 개정, AI 처리업체 추가·변경, 서비스 이름·웹 주소 표기 | [ADR-0027 Service Name Separation and Declared AI Processor Disclosure](decisions/ADR-0027-legal-ai-processor-disclosure.md) |
| wiki 문서 작성·유지보수 | [Policy](policy.md), [Maintenance Log](log.md) |

## Knowledge Areas

- [Decisions](decisions/index.md) — 장기 아키텍처·제품 결정(ADR).
- [Domains](domains/index.md) — 도메인 규칙·불변식.
- [Contracts](contracts/index.md) — 경계 넘는 API·행동 계약.
- [Raw Sources](raw/index.md) — 합성 근거가 된 원문 캡처.

## Authority

현재 동작의 기준은 code와 test다. 검토된 의도·제약·contract·변경 risk의 기준은 이 wiki 문서다. maintenance 연속성의 기준은 [Log](log.md)다. code와 wiki가 충돌하면 조용히 고치지 말고 충돌을 기록한 뒤 사람 맥락을 요청한다. 상세는 [Policy](policy.md).

## HTML Reference Docs

wiki 밖의 시각 문서: `docs/erd.html`(테이블 명세)·`docs/erd-diagram.html`(관계도)·`docs/schema.sql`(DDL)·`docs/api-spec.html`(API 명세)·`docs/implementation-status.html`(구현 현황)·`docs/login-comparison.html`(로그인 비교).
