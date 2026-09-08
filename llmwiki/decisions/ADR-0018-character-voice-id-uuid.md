---
schema_version: "llmwiki-1.0"
id: "ADR-0018"
type: "decision"
title: "Character Voice Mapping as a voice-svc Voice UUID Column"
description: "Replace the api-svc voice table with a nullable character.voice_id UUID that references a voice-svc Voice; NULL means subtitles-only calls, and the chat-svc session pin key becomes voiceId"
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
  - "alembic/versions/060_character_voice_uuid.py"
  - "app/models/character/character.py"
  - "app/services/character/chat_svc.py"
  - "scripts/seed.py"
  - "data/seed/content.json"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-09-08-character-voice-id-uuid.md"
related_docs:
  - "../raw/2026-09-08-character-voice-id-uuid.md"
  - "ADR-0017-conversation-progression-ownership.md"
  - "ADR-0007-s3-media-key-structure.md"
verification: "corroborated"
created_at: "2026-09-08"
updated_at: "2026-09-08"
review_after: "2026-12-08"
---
# Context

캐릭터의 목소리는 voice-svc가 발급한 영구 Voice UUID로 정해진다. 그 UUID는 통화 세션을 열 때 api-svc가 읽어 chat-svc에 싣고, chat-svc가 run에 pin해 발화 접수의 `voice_id`로 나른다. 매핑의 정본이 api-svc라는 원칙은 2026-08-19에 정해졌고(voice-svc는 매핑을 갖지 않는다), 값이 세트 이름에서 UUID로 바뀐 것은 2026-09-02다.

그런데 그 값을 담는 자리는 세트 시절 구조 그대로였다. `voice` 표(`id`·`description`·`voice_set`)에 캐릭터마다 자리표시자 행이 1:1로 붙고, `character.voice_id`(BIGINT FK)가 그 행을 가리키며, 실제 UUID는 이름이 거짓말하는 `voice_set` 컬럼에 있었다.

# Problem

- `voice` 표는 정보를 더하지 않는 순수 간접층이다. 캐릭터 8행에 성우 8행이 1:1로 붙고, 전부 같은 UUID를 들며, `description`은 "{handle} default voice"라는 자동 문구다.
- 런타임 소비자는 세션 오픈 시 UUID를 조회하는 함수 하나뿐이고, 공개 API 어디에도 노출되지 않는다.
- 컬럼 이름(`voice_set`)과 세션 키(`voiceSet`)가 값의 뜻(Voice UUID)을 말하지 않아 주석으로 방어하고 있었다.

# Decision Constraints

- NULL의 뜻("이 캐릭터의 통화는 음성 없이 자막만")과 조회 실패를 삼키는 계약은 유지한다 — 매핑 조회가 통화를 깨면 안 된다.
- voice-svc는 다른 DB이므로 FK를 걸 수 없다.
- api-svc와 chat-svc의 CD는 독립이라 세션 키 이름 변경은 소비자(chat-svc)가 먼저 두 이름을 받아야 한다.
- 값의 정본은 시드 번들이다(스키마는 모양만 정의한다).

# Decision

- `voice` 표를 지우고 `character.voice_id`가 voice-svc Voice UUID를 직접 든다. 컬럼 이름은 그대로, 타입은 `sa.Uuid(as_uuid=True)`, nullable, FK·인덱스 없음(조인이 없다).
- 마이그레이션 `060_character_voice_uuid`는 `voice.voice_set`이 UUID 모양인 행만 백필하고 나머지는 NULL로 둔다. downgrade는 `voice` 표와 정수 컬럼의 모양만 되살리고 값은 복구하지 않는다.
- 세션 오픈 본문의 키는 `voiceSet` → `voiceId`. chat-svc가 두 이름을 모두 받는 커밋을 먼저 배포한 뒤 api-svc를 배포하고, 그 다음 chat-svc가 옛 이름 폴백을 지운다.
- 시드 번들의 `character` 블록이 `voice_id`를 UUID 문자열로 싣는다. `voice` 블록과 `SEED_TABLES`의 `voice`는 없어진다.
- backoffice 미러(`backoffice/api-svc`)는 같은 날 `Voice` 모델을 지우고 `voiceId`를 UUID 또는 null로 받는다. 자리표시자 행 생성은 사라진다.

# Decision Rationale

정규화의 이득이 없는 간접층은 읽는 사람에게 "voice 표에 무엇이 더 있나"를 묻게 만들고, 실제로는 세션 오픈 조인 한 번을 위해 존재했다. 값이 UUID로 바뀐 순간 이름은 거짓이 됐고, prod가 아직 배포되지 않은 지금이 구조와 이름을 바꾸는 가장 싼 때다(audioRef→openingAssetId와 같은 판단).

# Alternatives Considered

- `voice.voice_set`을 `voice_uid` 등으로 리네임만 한다.
- `voice` 표를 유지하고 캐릭터별 Voice 발행 때 다시 손댄다.
- chat-svc 세션 키를 그대로 `voiceSet`으로 둔다.

# Why Alternatives Are Not Selected Now

- 리네임만 하면 간접층이 남아 캐릭터별 Voice 발행 때 한 번 더 바꿔야 한다.
- 캐릭터별 Voice 발행은 아직 계획 단계이고, 지금 구조를 바꾸는 비용이 그때보다 작다(공개 API 노출 0, 소비자 1곳).
- 세션 키만 남기면 이름이 값을 거짓말하는 유일한 자리가 서비스 경계에 남는다.

# Evidence

- raw: [2026-09-08 character voice id uuid](../raw/2026-09-08-character-voice-id-uuid.md)
- 코드: `app/services/character/chat_svc.py`의 `_voice_id_for`, `alembic/versions/060_character_voice_uuid.py`, `tests/migrations/test_character_voice_uuid_migration.py`
- 시드: `data/seed/content.json` `character` 블록 7행의 `voice_id`

# Accepted Downsides And Technical Debt

- 060이 `voice` 표를 지운 뒤 옛 태스크가 도는 창에서 `_voice_set_for`가 예외를 삼켜 None을 돌려주므로 그 창에 열린 세션은 자막 폴백이다(dev만, 태스크 교체로 회복).
- downgrade는 값을 복구하지 못한다. 필요하면 060 이전 시드 번들(git 이력)에서 `voice` 표를 다시 채운다.
- `voiceId` 존재 검증은 아직 없다. backoffice가 voice-svc `POST /voices/validate`로 대조할지는 후속이다.

# Must Preserve

- `voiceId`가 None이면 세션은 열리고 통화는 자막만 나온다. 매핑 조회 실패는 삼키고 None으로 처리한다.
- 매핑의 정본은 api-svc(시드 번들)다. chat-svc는 검증 없이 pin만 하고, voice-svc는 `voice_id` 직접 지정만 받는다.
- 배포 순서: chat-svc(두 이름 수용) → api-svc(060·`voiceId`) → chat-svc(폴백 제거).

# Reconsider When

- 캐릭터마다 여러 목소리(상황별·사용자 선택)가 필요해질 때 — 그때는 매핑 표가 다시 필요하다.
- voice-svc가 같은 DB로 합쳐져 FK를 걸 수 있게 될 때.

# Related Code And Documents

- `app/models/character/character.py`, `app/services/character/chat_svc.py`
- `alembic/versions/060_character_voice_uuid.py`, `tests/migrations/test_character_voice_uuid_migration.py`
- `docs/erd.html`, `docs/erd-diagram.html`, `docs/character-onboarding.md`
- chat-svc `docs/deployment/platform-api-chat-contract.md`(세션 body `voiceId`)

# Open Questions

- 캐릭터별 Voice 발행 시점과 시드 번들 갱신 절차.
