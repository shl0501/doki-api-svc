---
schema_version: "llmwiki-1.0"
id: "RAW-CHARACTER-VOICE-LANGUAGE-20260923-001"
type: "raw"
title: "Character voice per member language: character_voice bundle and character_voice_language rows"
description: "User decisions (2026-09-23): a voice-svc Voice is one language-specific model, api-svc maps a character to a bundle of per-language Voice UUIDs, the member locale picks the Voice and the chat-svc session locale, a missing language row rejects the call with 409, and the 2026-09-22 voice-svc multi-language design is retired"
status: "archived"
source_layer: "raw"
event_type: "decision"
sensitivity: "normal"
synthesis_status: "ingested"
owners:
  - "TBD"
tags:
  - "character"
  - "voice-svc"
  - "chat-svc"
  - "schema"
  - "backoffice"
related_docs:
  - "../decisions/ADR-0025-character-voice-language.md"
  - "../decisions/ADR-0018-character-voice-id-uuid.md"
verification: "corroborated"
created_at: "2026-09-23"
updated_at: "2026-09-23"
ingested_into:
  - "../decisions/ADR-0025-character-voice-language.md"
---
# Character voice per member language: character_voice bundle and character_voice_language rows

이 문서는 2026-09-23 사용자 결정과 코드 확인 결과의 원문 근거다. ADR-0023에 합성되었고 ADR-0018을 대체한다.

## Raw Input

- 사용자 결정(구조): api-svc가 `character_voice`(캐릭터 음성 묶음) 표와 `character_voice_language`(묶음 × 언어 → voice-svc Voice UUID) 표를 갖는다. `character.voice_id`는 묶음 id(BIGINT FK)가 된다. api-svc는 voice-svc의 UUID만 든다.
- 사용자 결정(voice-svc 경계): voice-svc의 Voice는 언어 특화 모델 하나이고, 그 Voice가 어떤 언어인지는 voice-svc가 안다. 캐릭터의 다국어는 api-svc가 언어별로 다른 Voice UUID를 고르는 것으로 푼다.
- 사용자 결정(언어 출처): 통화 언어는 회원 설정값이 정한다 — main에 같은 날 합류한 계정 콘텐츠 언어 `member.content_locale`(`ko`|`en`|`ja`, 089, ADR-0023)이 그 값이다. UI 언어 `preferred_locale`은 쓰지 않는다. api-svc는 그 언어의 UUID를 스스로 고른 뒤 `voiceId`를 싣고, 같은 언어를 chat-svc 세션 몸통 `locale`로도 보낸다. 언어 결정과 Voice 선택은 규칙 하나로 통일한다.
- 사용자 결정(없을 때): 요청 언어의 행이 없으면 통화는 409로 거절한다. "자막만" 폴백 특례를 두지 않는다.
- 사용자 결정(기존 설계 폐기): 2026-09-22에 쓴 voice-svc·backoffice의 `docs/VOICE-LANGUAGES.md`("Voice 하나 안에 언어별 baseline·`voice_languages`")는 폐기하고 이 안으로 통일한다.
- 확인된 사실:
  - 이 작업을 시작할 때 api-svc에는 UI 언어 `member.preferred_locale`(087)뿐이었다. 같은 날 main에 계정 콘텐츠 언어 `member.content_locale`(089_member_content_locale, ADR-0023)과 세션 `locale` 전달·`_content_locale_for`가 합류해 통화 언어의 출처가 됐다. 그래서 이 결정의 마이그레이션은 093, ADR은 0025다.
  - chat-svc는 세션 몸통의 `locale`을 이미 받아 `chapter_runs.locale`에 pin한다(0025, `SUPPORTED_CONTENT_LOCALES = ("ko", "en")`). api-svc가 보내지 않았을 뿐이다. 발화 접수 몸통에는 언어가 없고, `voice_id`만 나른다.
  - 백오피스 voice-svc의 retire 가드(`voice_publisher.py assert_unused`)는 backoffice api-svc `GET /api/v1/admin/voices/{voice_id}/characters`를 부른다. 이 조회가 `character.voice_id` 컬럼만 보면 매핑이 새 표로 옮겨간 뒤 200 + 빈 목록이 되어 fail-open이 된다. backoffice api-svc는 api-svc 모델의 손 복사본이라 같은 롤아웃에 묶어야 한다.
  - 시드 번들 `data/seed/content.json`은 062 시점에 멈춰 있었고 7캐릭터 전부 같은 Voice UUID(`61a12029-…`)를 썼다.
  - voice-svc `voices` 표에는 언어 컬럼이 없다. `POST /voices/validate`는 있으나 api-svc·backoffice api-svc는 부르지 않는다.

## Agent Notes

- `event_type: decision`. ADR-0018 "Reconsider When"의 첫 항목(캐릭터마다 여러 목소리가 필요해질 때 매핑 표가 다시 필요)이 발동된 것이라 ADR-0018을 `superseded`로 내리고 ADR-0023을 새로 썼다.
- NULL 묶음의 뜻이 바뀐다: 060에서는 "자막만", 093부터는 "위임 통화 409". chat-svc에 위임하지 않는 캐릭터(`chat_enabled=false`)는 voice-svc를 쓰지 않으므로 게이트 대상이 아니다.
- 인프라 실패(매핑 조회 자체가 죽음)는 여전히 삼켜 자막 폴백으로 연다 — ADR-0018 불변식을 잇는다. 운영 상태(행 없음)는 삼키지 않는다.
- voice-svc·backoffice의 `VOICE-LANGUAGES.md` 두 문서는 같은 날 새 결정으로 다시 썼다(둘 다 미커밋 설계안이라 이력 없이 교체). voice-svc 코드(`voices.language` 컬럼)와 백오피스 원장은 그 문서의 구현 순서 ②③으로 남겼다.

## Required Follow-up

- voice-svc `voices.language` 컬럼(0013)과 백오피스 제작 원장 `language` — 문서 구현 순서 ②.
- 백오피스 캐릭터 화면에서 Voice 목록을 언어별로 고르는 UI — 구현 순서 ③.
- 새 언어는 `SUPPORTED_CONTENT_LOCALES`(ADR-0023)와 묶음의 언어 행으로 들어온다. 별도 매핑 표는 없다.
