---
schema_version: "llmwiki-1.0"
id: "ADR-0025"
type: "decision"
title: "Character Voice per Member Language via character_voice Bundles"
description: "Map per-language Voice UUIDs in character_voice bundles, choose Voice and new session locale from the unified preferred-locale account selection, preserve durable pins, and reject missing languages with 409 VOICE_LANGUAGE_NOT_AVAILABLE"
status: "draft"
owners:
  - "TBD"
tags:
  - "character"
  - "voice-svc"
  - "chat-svc"
  - "schema"
  - "boundary"
applies_to:
  - "alembic/versions/093_character_voice_language.py"
  - "app/models/character/character.py"
  - "app/models/character/character_voice.py"
  - "app/services/character/voice_lookup.py"
  - "app/api/routes/admin_voices.py"
  - "alembic/versions/150_character_ko_base_voices.py"
  - "alembic/versions/194_character_ko_voices_f12_f14.py"
  - "app/services/conversation_voice/voice_assets.py"
  - "app/services/character/chat_svc.py"
  - "app/services/conversation/call_session.py"
  - "app/api/routes/conversations.py"
  - "app/api/routes/conversation_stream.py"
  - "scripts/seed.py"
  - "data/seed/content.json"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-10-13-unified-account-locale-prd-lld.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-23-character-voice-language.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-11-character-voice-authority-and-retire-guard.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-10-07-hindi-locale.md"
related_docs:
  - "../raw/2026-09-23-character-voice-language.md"
  - "ADR-0018-character-voice-id-uuid.md"
  - "ADR-0023-account-content-locale.md"
  - "ADR-0020-conversation-progression-ownership.md"
  - "../contracts/CONTRACT-0003-conversation-turn-voice-replay.md"
verification: "corroborated"
created_at: "2026-09-23"
updated_at: "2026-10-29"
review_after: "2026-12-23"
---

## 2026-10-22 Addendum — Korean Base Voices per Character

사용자가 캐릭터 7명에게 ko base Voice 를 하나씩 골랐다(그 전에는 한국어 캐릭터가 모두 1-ai 하나였다).
`alembic/versions/150_character_ko_base_voices.py` 가 이름으로 캐릭터를 찾아 묶음의 ko 행을 바꾼다.
2026-11-10 사용자가 세 캐릭터를 새 ko base(ko-F-12~14)로 바꿨다 — `alembic/versions/194_character_ko_voices_f12_f14.py` 가 같은 방식으로 ko 행을 바꾼다. 표는 지금 값이다.

| 캐릭터 | Voice |
|---|---|
| 이서연 | `ko-F-2` |
| 서지안 | `ko-F-4` |
| 박세라 | `ko-F-5` |
| 남규리 | `ko-F-14` |
| 강하린 | `ko-F-8` |
| 윤서린 | `ko-F-13` |
| 정다온 | `ko-F-12` |

- 묶음이 없거나 다른 캐릭터와 같이 쓰면 그 캐릭터만의 새 묶음을 만든다. 다른 언어 행은 그대로 둔다.
- 시드 `data/seed/content.json` 의 묶음 1·3·7 과 `data/characters/jung-daon.json` 도 같은 값으로 바꿨다.
- 이 UUID 들은 voice-svc seed 에만 있다. 환경의 voice-svc 가 그 seed 를 가진 뒤에 이 리비전이 돌아야 한다(prod 는 voice-svc 승격이 먼저).

## 2026-10-22 Addendum — Voice Labels for Operators

운영자가 언어 행에 UUID 를 넣을 때 무엇을 고르는지 알아볼 수 있도록 `GET /api/v1/admin/voices`(`X-Admin-Token`)를 추가했다.
voice-svc `GET /api/v1/voices` 를 그대로 옮기고 저장하지 않는다. 값의 정본은 voice-svc 다.

- `name` 은 voice-svc 의 고유한 운영용 이름(`ko-F-1`)이다.
- `display_name`·`description` 은 우리 서비스가 그 목소리를 부르는 이름·묘사이고 백오피스가 바꾼다.
- `provider_title`·`provider_description` 은 현재 버전 baseline 의 Fish 모델 이름·묘사다.
- voice-svc 주소·토큰이 없거나 응답을 못 받으면 503 이다. 매핑·409·pin 계약은 바뀌지 않는다.

## 2026-10-13 Supersession

사용자가 승인한 `2026-10-13-prd.md`와 `2026-10-13-lld.md`가 독립 계정 언어 입력과 2026-10-12 두 컬럼 영구 유지 계획을 대체한다. 원문은 `/Users/johnhuh619/Documents/Codex/2026-10-12/new-chat/outputs/unified-account-locale/`에 있으며 [새 결정 근거](../raw/2026-10-13-unified-account-locale-prd-lld.md)와 [ADR-0023](ADR-0023-account-content-locale.md)을 따른다.

이 ADR의 Voice 묶음·언어별 UUID·409·retire 가드·세션 pin 계약은 유지한다. 독립 member.content_locale을 계정 언어 정본으로 읽던 입력만 preferred locale에서 도출한 콘텐츠 코드로 대체한다.

Stage A는 같은 행의 두 컬럼을 임시로 해석하고 함께 저장한다. 최종 B/C는 preferred-only 런타임과 별도 컬럼 삭제다. 별도 A·B 릴리스와 C contract migration을 로컬로 준비했고 운영 배포·C 컬럼 삭제·실제 Hindi 제공은 완료로 기록하지 않는다. 과거 Context와 migration 설명은 당시의 이력이다. 현재 전환·복구 gate는 [runbook](../../docs/runbooks/unified-account-locale.md)을 따른다.

# Context

ADR-0018은 캐릭터당 목소리 하나를 `character.voice_id`(voice-svc Voice UUID)에 직접 두었다. 같은 날 main에 합류한 ADR-0023은 계정 콘텐츠 언어 `member.content_locale`(`ko`|`en`|`ja`, 089)을 새 chat-svc 세션의 `locale`로 보내기 시작했다. 음성은 여전히 캐릭터당 UUID 하나라 언어를 따라가지 못했다.

2026-09-23 사용자가 회원 언어에 따라 다른 목소리로 통화하도록 결정했다. voice-svc의 Voice는 언어 특화 모델 하나이고 그 언어는 voice-svc가 안다. api-svc는 UUID만 들되, 캐릭터마다 언어별 UUID를 한 벌로 묶어 둔다. 이것은 ADR-0018 "Reconsider When"의 첫 항목이 발동된 것이다.

# Problem

- 캐릭터당 UUID 하나로는 회원 언어에 맞는 Voice를 고를 수 없다.
- 언어를 정하는 입력이 통화 경로 어디에도 없었다 — `POST /conversations/{id}/calls`는 몸통이 없고, 스트림 요청 스키마에도 언어가 없다.
- 2026-09-22 voice-svc·backoffice 설계 문서는 "Voice 하나 안에 언어별 baseline"을 택해 api-svc 매핑을 하나로 유지하려 했으나, 사용자는 Voice = 언어 하나로 통일했다.

# Decision Constraints

- voice-svc는 다른 DB라 FK를 걸 수 없고, UUID 존재 검증은 여전히 하지 않는다(ADR-0018 accepted debt).
- 매핑 조회의 인프라 실패가 통화를 깨면 안 된다(ADR-0018 불변식).
- 백오피스 voice-svc의 retire 가드는 backoffice api-svc `GET /api/v1/admin/voices/{voice_id}/characters`를 보며 fail-closed다. 매핑 자리가 옮겨가면 이 조회도 같이 옮겨가야 한다.
- backoffice api-svc는 api-svc 모델의 손 복사본이다. 두 앱은 같은 DB를 쓴다.
- 시드 번들은 새 캐릭터의 처음 값만 싣고, 배포의 seed load는 기존 행을 덮지 않는다.

# Decision

- 표 두 개를 둔다(093). `character_voice`(묶음: `id`, 운영자용 `name`)와 `character_voice_language`(`character_voice_id` FK CASCADE, `language`, `voice_id` UUID, `(묶음, 언어)` 유일, 언어 토큰은 chat-svc `chapter_runs.locale`과 같은 문법 `^[a-z]{2,3}(-[A-Za-z0-9]{2,8})?$`을 CHECK로). `character.voice_id`는 UUID에서 `character_voice.id` BIGINT FK(RESTRICT, nullable, 인덱스)로 바뀐다. `voice_id`에 유일 제약은 없다(여러 묶음이 같은 Voice를 쓸 수 있다).
- 093 백필: `character.voice_id`가 있던 캐릭터마다 묶음 하나(`name` = handle, 없으면 `character-<id>`)와 `ko` 행 하나를 만든다. 이 리비전 이전의 통화는 전부 한국어였다. downgrade는 `ko` 행의 UUID를 되살린 컬럼에 돌려준다(값 복구 가능, 다른 언어 행은 사라진다).
- 언어 결정과 Voice 선택은 한 줄기다(`app/services/character/voice_lookup.py`): ADR-0023의 공통 계정 조회 `read_account_locale`가 도출한 콘텐츠 코드 → `pick_voice(character_id, language)` → 캐릭터 묶음의 그 언어 행 → 없으면 `VoiceLanguageUnavailable`을 반환한다. A는 legacy 쌍을 해석하고 B/C는 preferred locale만 읽는다. 묶음이 NULL인 캐릭터도 같은 예외다(`available`이 빈 목록). `resolve_call_voice(db, member_id, character_id)`와 새 세션 오픈은 같은 언어로 Voice UUID와 session locale를 고르며 언어를 두 번 계산하지 않는다.
- 세션 몸통은 `{"voiceId", "locale", "userDisplayName", "carryoverFromRunId"?}`다. `voiceId`는 고른 UUID, `locale`은 같은 언어다. chat-svc는 둘 다 검증 없이 run에 pin한다(`voiceId`는 발화 접수의 `voice_id`로, `locale`은 콘텐츠 언어로). `call_session.py`의 body 화이트리스트에 `locale`이 더해진다(부분집합 검사라 저장된 옛 요청은 그대로 유효, `version` bump 없음).
- 409 표면화: 코드 `VOICE_LANGUAGE_NOT_AVAILABLE`, `detail = {"code", "retryable": false, "locale", "available"}`(ADR-0023의 `LOCALE_NOT_AVAILABLE` 과 같은 `locale` 키). `POST /conversations/{character_id}/calls`는 `chat_enabled` 캐릭터에 한해 통화 행을 만들기 **전에** 검사해 거절한다. 스트림 두 경로(`messages:stream`·`opening:stream`)와 비스트림 메시지 경로는 세션 오픈 중 던져진 예외를 같은 409로 매핑한다. `_open_run`의 광역 예외 삼킴은 이 예외만 통과시킨다.
- 언어 조회 실패는 ADR-0023대로 새 run을 만들지 않는다(기본 언어 대체 없음). Voice 매핑 조회 자체가 죽는 인프라 실패만 `_voice_id_for`가 삼켜 `voiceId: null`로 세션을 연다(자막 폴백, ADR-0018 불변식). 운영 상태(행 없음)는 삼키지 않는다.
- backoffice api-svc: 모델 사본 갱신, `list_characters_using_voice`는 `character ⋈ character_voice_language` DISTINCT(경로·응답 계약 그대로), 캐릭터 admin `voiceId`는 묶음 id(`int | null`, 있는 묶음이어야 함 — 422), 응답에 `voice: {id, name, languages}` 추가, 묶음 CRUD `GET/POST /api/v1/admin/character-voices`, `GET/PATCH/DELETE /character-voices/{id}`(캐릭터가 쓰면 409), `PUT/DELETE /character-voices/{id}/languages/{language}`.
- 시드: `SEED_TABLES`에 `character_voice`·`character_voice_language`가 `character` 앞에 온다. 번들은 7캐릭터마다 묶음 하나와 `ko` 행 하나를 싣고 `alembic_revision`은 093이다.

# Decision Rationale

Voice = 언어 하나로 두면 voice-svc는 언어 컬럼 하나만 알면 되고 발행·retire·오프닝 조회 키가 언어를 몰라도 안전하다(언어가 다르면 UUID가 다르다). 언어별 baseline을 Voice 안에 중첩하는 설계는 voice-svc 원장·계약·seed를 크게 바꾸고 발화 접수에 언어를 실어야 했다. 매핑을 api-svc가 드는 비용은 표 두 개와 조회 함수 하나다. 언어 결정을 api-svc 한 곳에 두면 콘텐츠 언어(chat-svc `locale`)와 음성 언어가 한 결정에서 나온다.

# Alternatives Considered

- 2026-09-22 설계: `voices.current_version_id` → `voice_languages(voice_id, language)`, 발화 접수 몸통에 `language`, voice-svc가 409를 낸다.
- 묶음 없이 `character_voice(character_id, language, voice_id)` 한 표.
- 언어 행이 없으면 기본 언어 행이나 자막만으로 폴백.
- 언어를 요청 바디로 받는다.

# Why Alternatives Are Not Selected Now

- Voice 안의 언어 축은 사용자가 폐기했다 — 두 곳(voice-svc·api-svc)에 언어가 생기고 voice-svc 작업이 훨씬 크다.
- 한 표 구조는 캐릭터·언어 조합을 묶음으로 재사용할 수 없고, 사용자가 묶음 + 언어 두 표를 명시했다.
- 폴백은 "소리는 나는데 언어가 다른" 통화를 만든다. chat-svc의 `LOCALE_NOT_AVAILABLE`과 같은 태도로 거절한다.
- 요청 바디 언어는 iOS/WEB 변경을 요구하고 계정 설정(ADR-0023)과 어긋날 수 있다. 계정 설정이 정본이다.

# Evidence

- raw: [2026-09-23 character voice language](../raw/2026-09-23-character-voice-language.md)
- 코드: `alembic/versions/093_character_voice_language.py`, `app/models/character/character_voice.py`, `app/services/character/voice_lookup.py`, `app/services/character/chat_svc.py`(`_open_run`·`ensure_run_for_call`), `app/api/routes/conversations.py`(`start`), `app/api/routes/conversation_stream.py`
- 테스트: `tests/migrations/test_character_voice_language_migration.py`, `tests/services/test_voice_lookup.py`, `tests/routes/test_conversations_api.py`(`test_call_start_*`), `tests/test_chat_stream_ledger.py`(세션 몸통 `voiceId`+`locale`), `tests/test_seed_bundle_contract.py`
- backoffice 레포 `api-svc/app/services/character/voice_ledger.py`, `api-svc/app/services/character/ledger.py`(`list_characters_using_voice`), `api-svc/tests/routes/test_admin.py`(`test_voice_characters_*`·`test_character_voice_*`)
- chat-svc: `chapter_runs.locale`(0025)과 세션 몸통 `locale`·`voiceId` 수용은 이미 있었다. 이번 변경은 chat-svc 코드를 건드리지 않는다.

# Accepted Downsides And Technical Debt

- `voiceId` 존재 검증은 여전히 없다. 잘못된 UUID는 voice-svc 400 → chat-svc 자막 폴백으로 드러난다.
- en-US 회원은 운영자가 묶음에 `en` 행을 넣기 전까지 통화가 409다(의도된 동작). en 콘텐츠가 chat-svc에 발행되지 않았으면 그 다음 관문(chat-svc `LOCALE_NOT_AVAILABLE`)에서 거절된다.
- 백오피스 admin 앱은 손 복사본이라 093과 같은 롤아웃에 묶지 않으면 retire 가드가 200 + 빈 목록으로 fail-open이 되는 창이 생긴다.
- 사용처 조회와 retire 사이의 잠금 부재는 ADR-0018과 같다.
- 시드 번들 값을 고쳐도 기존 캐릭터 행에는 반영되지 않는다. 기존 캐릭터의 언어 행은 어드민으로 넣는다.
- `docs/schema.sql`은 여전히 009 시점 DDL이다.

# Must Preserve

- 매핑의 정본은 api-svc DB(`character.voice_id` → `character_voice` → `character_voice_language`)다. chat-svc·voice-svc는 매핑을 갖지 않고 pin만 한다.
- 언어 결정과 Voice 선택은 `resolve_call_voice` 하나를 거친다. 통화 시작·스트림·prepared 세션 경로가 각자 언어를 계산하지 않는다.
- 요청 언어의 행이 없으면 409 `VOICE_LANGUAGE_NOT_AVAILABLE`(`retryable: false`). 다른 언어 Voice로 대신 읽지 않는다.
- Voice 매핑 조회의 인프라 실패는 삼키고 `voiceId: null`로 세션을 연다. 언어 조회 실패는 ADR-0023대로 run을 만들지 않는다.
- 세션 몸통의 `locale`은 `voiceId`를 고른 언어와 같다.
- retire 가드 조회는 `character_voice_language` 기준이며 언어·활성 여부와 무관하게 전부 돌려준다. fail-closed.
- 시드 번들은 새 캐릭터의 처음 값만 싣는다. seed load는 기존 행을 덮지 않는다.
- 롤아웃: api-svc 093 + backoffice api-svc(사본·retire 가드·admin) + 시드 번들을 한 번에.

# Hindi Availability

`125_content_locale_hi`부터 콘텐츠 코드 `hi`를 지원한다. 2026-10-13 단일 계정 규칙에서는 `preferred_locale=hi-IN`에서 `hi`를 도출해 Voice를 선택한다. 실제 제공을 위해 voice-svc에서 발행한 힌디어 Voice UUID를 캐릭터의 `character_voice` 묶음에 `character_voice_language.language='hi'`로 연결해야 한다. 임의 UUID나 다른 언어 Voice를 채우지 않으며, 힌디어 매핑이 없으면 `409 VOICE_LANGUAGE_NOT_AVAILABLE`을 반환한다. 기존 캐릭터의 매핑은 seed load가 덮어쓰지 않으므로 운영자 매핑 등록이 필요하다.

새 세션에는 고른 UUID와 `locale='hi'`가 함께 고정된다. 진행 중인 run과 저장된 통화 요청의 Voice는 계정 설정이나 매핑을 바꿔도 유지한다. 테스트용 UUID는 실제 힌디어 Voice 발행을 대신하지 않는다.

# Reconsider When

- 회원 설정 없이 통화 단위로 언어를 고르게 될 때(요청 바디 언어).
- voice-svc가 같은 DB로 합쳐져 FK를 걸 수 있게 될 때.
- 한 언어 안에서 상황별·사용자 선택 목소리가 필요해질 때 — 그때는 `character_voice_language`의 키가 언어만으로 부족하다.

# Related Code And Documents

- ADR-0018(대체됨) — 컬럼 하나 시절의 결정과 retire 가드 계약. 가드 계약의 경로·응답은 그대로다.
- chat-svc `docs/deployment/platform-api-chat-contract.md`(세션 body `voiceId`·`locale`)
- voice-svc `docs/VOICE-LANGUAGES.md`, backoffice `voice-svc/docs/VOICE-LANGUAGES.md` — 같은 날 이 결정으로 다시 썼다(Voice = 언어 하나, voice-svc `voices.language` 후속).
- backoffice 레포 `api-svc/README.md`, `frontend/screens/_COMMON.md`
- `docs/erd.html`, `docs/character-onboarding.md`

# Open Questions

- voice-svc `voices.language`(0013)와 `POST /voices/validate` 응답의 `language`를 언제 붙일지 — 붙으면 어드민 `PUT .../languages/{language}`에서 UUID의 언어를 대조할 수 있다.
- `ja-JP` 로케일 추가 시점.
