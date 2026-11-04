---
schema_version: "llmwiki-1.0"
type: "index"
title: "Decisions"
description: "Router for backend2 architecture decision records"
status: "current"
owners:
  - "TBD"
tags:
  - "index"
  - "decision"
verification: "corroborated"
created_at: "2026-07-09"
updated_at: "2026-11-04"
---
# Decisions

backend2의 장기 아키텍처·제품 결정 기록(ADR)이다. 각 줄 설명을 보고 펼칠 문서를 고른다.

- [ADR-0001 Member Identity Persistence](ADR-0001-member-identity-persistence.md) — 로그인이 provider sub 해시(stateless)에서 DB upsert로 전환된 이유와, JWT sub가 실제 member PK인 규약.
- [ADR-0002 Hybrid Session Tokens](ADR-0002-hybrid-session-tokens.md) — 액세스는 stateless JWT, 리프레시는 auth_session에 해시 저장·회전하는 하이브리드 토큰 모델과 남은 하드닝.
- [ADR-0003 ERD v2 Restructure](ADR-0003-erd-v2-restructure.md) — 피드 제거·쇼츠 신설·채팅과 통화의 로그 통합·프로필 갤러리 재활용을 담은 스키마 재설계.
- [ADR-0004 Denormalized Counters](ADR-0004-denormalized-counters.md) — 캐시 카운터는 원자적 델타 UPDATE, 갤러리는 매 조회 COUNT로 나눈 이유.
- [ADR-0005 Opaque Cursor](ADR-0005-opaque-cursor.md) — 목록 페이지네이션에 Base64(JSON) 불투명 커서를 공용 모듈로 쓰는 결정.
- [ADR-0006 Pragmatic Layered](ADR-0006-pragmatic-layered.md) — route/service/model 3계층을 얇게 유지하고 repository 추상화를 두지 않는 결정.
- [ADR-0007 S3 / CDN Media Key Structure](ADR-0007-s3-media-key-structure.md) — 미디어 S3 key를 `api-svc/characters/{id}/{category}/{assetId}/{variant}` 규약(서비스 접두사·캐릭터 종속·UUID·불변 key)으로 두고, 결제 접근은 path 분리 대신 DB 필터링으로 하는 결정.
- [ADR-0008 Character Chat Core Port](ADR-0008-character-chat-port.md) — (superseded by ADR-0020, 코드는 2026-09-29 제거) 연구 레포의 검증된 페르소나 채팅 코어를 무의존 하이브리드 이식(lift+재작성)하고, LLM 성공 후 영속화·DEBUG 한정 dev 폴백을 규약화한 결정.
- [ADR-0009 Reply Bubble Segmentation](ADR-0009-reply-bubble-segmentation.md) — (superseded by ADR-0020, `replies[]` 계약은 유지) LLM 응답을 서버에서 문단 분절해 세그먼트당 행 저장 + replies[] 배열 계약으로 반환하는 결정(스트리밍 호환).
- [ADR-0010 Media-level Tagging and Profile usage_type](ADR-0010-media-tagging-and-profile-usage.md) — profile·shorts·gallery를 공유 media 행에 정규화 태그 사전(tag·media_tag)으로 태깅하고, 프로필을 explore_video·profile_photo로 구분하는 결정.
- [ADR-0011 Character as a Profile Entity](ADR-0011-character-profile-fields.md) — character에서 total_follower·is_online·introduce를 제거하고 신상 필드(gender·age·description·job·height·hobby·likes·tmi)를 추가, follower_count 기능을 접는 결정.
- [ADR-0012 Call Video Roles via play_type](ADR-0012-call-video-play-type.md) — (superseded by ADR-0014) 통화 영상을 idle·speaking·reaction으로 구분(character_video.play_type), emotion을 idle 무드로 재사용, GET /characters/{id}/call-videos로 묶어 제공.
- [ADR-0013 Character Signature Actions](ADR-0013-character-signature-actions.md) — 영상통화에서 유저가 클릭으로 발동하는 캐릭터별 고유 행동을 전용 character_action 테이블(label·icon·순서)로 두는 결정(설계 확정, 미구현).
- [ADR-0014 Character Clip Asset/Placement Split](ADR-0014-character-clip-asset-placement.md) — 생성 파이프라인 결과물을 담기 위해 영상을 자산(character_clip)과 배치(character_clip_slot)로 나누고, 카탈로그의 clip_key를 S3 key와 DB 식별자로 함께 쓰는 결정.
- [ADR-0015 Relationship Stage Progression](ADR-0015-relationship-stage-progression.md) — (superseded by ADR-0020) 회원↔캐릭터 진행 단계를 member_character.stage에 두고 통화 미션 클리어로 올리며, stage 3(여자친구)을 텍스트 채팅의 서버측 게이트로 삼는 설계. 소유권 원칙만 살아남고 메커니즘은 폐기.
- [ADR-0016 Per-Stage Call Clip Sets](ADR-0016-clip-stage-sets.md) — 관계 단계마다 의상·장소가 다른 통화 클립 세트를 한 벌씩 두기 위해 character_clip.stage를 더하고, 유일 제약과 S3 폴더를 단계별로 가르며, call-clips를 ?stage= 로 한 단계만 내려주는 결정.
- [ADR-0020 Conversation Progression Ownership](ADR-0020-conversation-progression-ownership.md) — 관계 진행의 정본을 api-svc에 두고 chat-svc를 판정·생성 엔진으로 좁히는 결정. 엔진은 진행에 대한 거부권을 갖지 않고, 여정 완주 판정과 편성 위치 조회를 chat-svc에서 걷어낸다(ADR-0015 대체).
- [ADR-0018 Character Voice Mapping as a voice-svc Voice UUID Column](ADR-0018-character-voice-id-uuid.md) — (superseded by ADR-0023) api-svc `voice` 표를 없애고 voice-svc Voice를 가리키는 nullable `character.voice_id` UUID로 대체하는 결정. NULL은 자막 전용 통화를 뜻하고, chat-svc 세션 pin 키는 `voiceId`가 된다.

- [ADR-0019 Character Stage Consolidation](ADR-0019-stage-consolidation.md) — chapter 식별자·대화 콘텐츠를 stage 원장으로 합치고 외부 계약은 유지하는 결정.
- [ADR-0021 PortOne V2 Payment Integration](ADR-0021-portone-payment-integration.md) — 나이스페이 직연동을 걷고 포트원 V2 를 경유하며, 결제 성공을 클라이언트가 아니라 서버 조회로 판정하고, 카드번호를 서버가 만지지 않도록 빌링키 발급을 클라이언트 SDK 로 옮긴 결정(KCP 본인인증은 별도 채널, 결제 진입점에 선택적 성인인증 게이트).
- [ADR-0022 Atomic Credit Commerce](ADR-0022-credit-commerce.md) — 서버 상품 가격, lot 단위 무료 우선 소비·만료·환불, 멱등 구매 트랜잭션과 paid 쇼츠 서버 권한을 묶은 결정.

- [ADR-0023 Unified Account Locale and New Session Pinning](ADR-0023-account-content-locale.md) — nullable preferred locale를 단일 계정 선택으로 삼고 기존 콘텐츠 필드는 도출하며, A 임시 두 컬럼 저장·B 참조 제거·C 별도 컬럼 삭제와 기존 세션 고정을 보존하는 결정이다.
- [ADR-0024 Resumable Video Call](ADR-0024-resumable-call.md) — finalize·포기 전의 통화는 이탈해도 active 로 남고 재진입이 같은 call_id·같은 run 으로 돌아가며 전사 조회와 정산이 가능하다는 결정이다.
- [ADR-0025 Character Voice per Member Language via character_voice Bundles](ADR-0025-character-voice-language.md) — 언어별 Voice UUID 묶음에서 단일 preferred locale 계정 선택으로 Voice와 새 세션 locale를 함께 고르고, 저장된 pin을 보존하며 없는 언어는 409 `VOICE_LANGUAGE_NOT_AVAILABLE`로 거절하는 결정이다(ADR-0018 대체).
- [ADR-0026 Environment Settings versus Database Policy Settings](ADR-0026-app-settings-store.md) — 환경마다 달라지는 값은 닫힌 쪽으로 떨어지는 기본값과 함께 환경 설정에 두고, 배포 없이 바꾸는 제품 정책은 공개 구분이 있고 코드 기본값이 없는 `app_config` 행에 두는 결정이다.
- [ADR-0027 Service Name Separation and Declared AI Processor Disclosure](ADR-0027-legal-ai-processor-disclosure.md) — 약관이 서비스 이름(Ping)을 회사명과 나눠 적고, 개인정보처리방침의 AI 처리업체 목록을 이 서비스의 호출 설정이 아니라 실제로 이용자 데이터를 받는 업체의 선언 목록에서 렌더링하는 결정이다.

- [ADR-0028 Interactive Stage Prelude and In-person Arrival](ADR-0028-interactive-stage-story.md) — 만남 전 선택·연락·도착을 패널로 표현하고 기존 단계 식별자와 진행·정산을 보존하는 계약이다.
- [ADR-0030 Call Clip Sets via Repository Bundle and Deploy Job](ADR-0030-call-clip-sets-via-deploy-job.md) — 생성한 통화 영상 세트를 레포 묶음과 배포 잡으로 등록하고, 세대로 구분해 공개 시 옛 세트를 내리며, 감정 51편 이름을 분류에 더하는 결정이다.
- [ADR-0029 Character Profile Card and Content Locale for Authored Content](ADR-0029-character-profile-card-and-content-locale.md) — 언어별 프로필 카드·단계별 TMI·패널과 한국어 폴백을 유지하고, 프로필·탐색 언어는 명시 query 또는 단일 preferred locale 계정 선택에서 도출하는 결정이다.
- [ADR-0032 Signed Media URLs and Access-Class Key Layout](ADR-0032-signed-media-urls-and-access-class-keys.md) — 원본은 api-svc 가 구간에 맞춘 만료로 서명한 CloudFront 주소로만 열리고, key 는 `api-svc/{public|protected}/characters/{id}/{assetId}`(무작위 자산 id, 용도 없음)로 옮기며, 응답은 저장 위치에서 온 식별자를 싣지 않는다.
- [ADR-0031 Store In-app Purchase of Consumable Credits](ADR-0031-store-in-app-purchase.md) — 앱 크레딧을 스토어 소모성 상품으로 팔고, 애플 JWS 는 오프라인 서명 검증·구글은 Play API 조회로 판정하며, 스토어 거래 id 로 멱등인 `payment` 행에 남기고 스토어 환불 알림으로 회수하는 결정이다.
- [ADR-0034 Trade Party and Withdrawal Retention](ADR-0034-trade-party-and-withdrawal-retention.md) — 거래 기록이 회원 번호를 발급하는 거래 당사자를 가리켜, 탈퇴는 회원만 지우고 거래 기록은 기록별 법정 기간이 끝날 때까지 남았다가 하루 한 번 파기되는 결정이다.
- [ADR-0033 Character Registration via Repository Definition and Deploy Job](ADR-0033-character-registration-via-deploy-job.md) — 시드 묶음 뒤에 추가한 캐릭터를 빈 DB 에서 건너뛰는 마이그레이션이 아니라 레포 정의 파일과 시드 뒤에 도는 배포 잡으로 등록하는 결정이다.
- [ADR-0035 api-svc Layering and Use-case Rules](ADR-0035-api-svc-layering-and-usecase-rules.md) — (draft) 같은 기능은 입구 하나, 라우트는 DB 를 쓰지 않고 유스케이스가 트랜잭션을 확정하며, 업무 예외·전역 처리기·주입 클라이언트·DB 시계·조건부 상태 전이·유일 키 멱등과 잠금 순서·확장·축소 마이그레이션 규칙을 정한다. 축 PR 마다 코드에 반영하고 마지막에 ADR-0006 을 대체한다.
