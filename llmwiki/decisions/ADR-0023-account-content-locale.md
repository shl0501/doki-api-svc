---
schema_version: "llmwiki-1.0"
id: "ADR-0023"
type: "decision"
title: "Account Content Locale Persistence and New Run Pinning"
description: "Persist ko/en/ja content preference on Member and forward it only when creating a new chat-svc session"
status: "draft"
owners:
  - "TBD"
tags:
  - "member"
  - "locale"
  - "chat-svc"
applies_to:
  - "app/models/member/member.py"
  - "app/api/routes/members.py"
  - "app/services/character/chat_svc.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-10-05-hindi-ui-locale.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-22-account-content-locale.md"
related_docs:
  - "ADR-0020-conversation-progression-ownership.md"
  - "../raw/2026-09-22-account-content-locale.md"
verification: "corroborated"
created_at: "2026-09-22"
updated_at: "2026-10-05"
---
# Context

사용자는 콘텐츠 언어를 계정별로 기억하고 다음 대화에 적용하기로 했다. 앱 UI 언어와 사용자 입력 언어는 별개이며, 기기 언어·IP로 콘텐츠 언어를 자동 확정하지 않는다.

# Decision

- `member.content_locale`은 `ko | en | ja` 중 하나이며 기본값은 `ko`다. 기존 회원·게스트와 신규 회원 모두 같은 기본값을 갖는다.
- `GET /api/v1/members/me` 응답에 `content_locale`을 싣는다. JWT에는 넣지 않고 DB에서 읽으므로 다른 기기나 새 로그인에서도 계정 설정을 사용한다.
- 인증된 본인은 `PATCH /api/v1/members/me/preferences`에 `{"content_locale":"en"}`을 보내 설정한다. 응답은 같은 형태이며 잘못된 값·누락·null·다른 필드는 422다. 닉네임·생년월일·성별을 다시 받는 기존 프로필 수정과 분리한다.
- 계정 선호와 캐릭터별 제공 여부는 다르다. `ja`도 저장할 수 있지만 콘텐츠가 없으면 새 대화 요청은 `409 LOCALE_NOT_AVAILABLE`로 실패한다. chat-svc의 해당 오류를 공개 API의 `detail.code`와 `detail.locale`로 전달한다.
- `_open_run`은 기존 사용 가능한 run을 먼저 재사용한다. 새 run을 만들 때만 계정 설정을 별도 짧은 DB 세션으로 읽고 chat-svc session body의 `locale`로 보낸다. HTTP 요청 전에 DB 세션을 반환한다.
- 설정 조회 실패나 회원 부재는 신규 생성을 막는다. 한국어 자동 대체를 하지 않는다. 언어를 바꿔도 이미 고정한 run·carryover·관계·진행도는 수정하지 않는다.

# Concurrent Changes

설정 변경과 새 대화 생성이 겹치면 생성 직전에 읽은 커밋된 값을 사용한다. 그 뒤의 설정 변경이 이미 생성 중이거나 시작한 대화의 언어를 바꾸지는 않는다. 별도의 사용자 전역 잠금은 추가하지 않는다.

# Storage and Rollout

`089_member_content_locale`은 `088_stage_intro_panels` 다음 migration이며 NOT NULL·server default·허용값 CHECK를 추가한다. downgrade는 새 설정 컬럼을 제거하므로 선호 언어가 소실된다. 운영에서는 chat-svc locale 지원 → api-svc migrate → api-svc serve 순서를 따른다. 앱 UI는 별도 구현이다.

# Verification

계정별 저장·새 요청 조회·프로필 갱신 보존과 잘못된 입력을 검사한다. session body 전달, 기존 run 유지, 설정 조회 실패시 무생성, 미제공 언어 409와 SSE admission 반환을 테스트한다. 실제 migration은 disposable PostgreSQL에서 backfill·새 행 기본값·제약을 검증한다.

## Main Integration

기존 preferred_locale은 UI 언어이며 `ko-KR | en-US | ja-JP | hi-IN`를 허용한다. 같은 preferences endpoint에서 content_locale 또는 preferred_locale 중 한 필드만 받아 각각 저장한다. 일반 대화는 새 session 요청에, 통화는 최초 durable session_request에 콘텐츠 언어를 고정한다. 저장된 통화 요청과 기존 run은 이후 설정 변경으로 다시 쓰지 않는다. 통화 생성 작업자의 LOCALE_NOT_AVAILABLE도 관찰 요청에 409로 전달한다.

## Hindi UI Support

2026-10-05 요청은 기존 영어·일본어와 같은 화면 번역 추가다. 웹·iOS·Android의 화면 언어 `hi-IN`을 계정에 저장한다. `103_member_preferred_locale_hi`는 UI 언어 CHECK만 확장하며 `content_locale`과 기존 run·Voice 선택은 바꾸지 않는다. 힌디어 선호가 있는 동안 downgrade는 거절해 데이터 손실을 막는다.

힌디어 법적 문서 8종은 `hi-IN/GLOBAL`로 준비하고 게시 스크립트의 `--locale hi-IN`으로 해당 언어만 동결한다. 다른 언어의 불변 파일과 한국어 레거시 약관 retirement는 이 작업으로 바꾸지 않는다. 배포는 API migration과 힌디어 약관 seed load 후 클라이언트 순서다. 운영에 요청한 언어의 문서가 없으면 기존 클라이언트 계약대로 다른 언어 문서로 동의를 완료하지 않는다.

콘텐츠와 음성의 힌디어 제공 여부는 별도 확인 사항이다. `content_locale` 허용값은 여전히 `ko | en | ja`다. 화면 언어를 보고 콘텐츠 언어나 Voice를 임의로 바꾸지 않는다.
