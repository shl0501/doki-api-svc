---
schema_version: "llmwiki-1.0"
id: "ADR-0018"
type: "decision"
title: "Character Voice Mapping as a voice-svc Voice UUID Column"
description: "Replace the api-svc voice table with a nullable character.voice_id UUID that references a voice-svc Voice; NULL means subtitles-only calls, and the chat-svc session pin key becomes voiceId"
status: "superseded"
superseded_by: "ADR-0025-character-voice-language.md"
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
  - kind: "raw"
    path: "llmwiki/raw/2026-09-11-character-voice-authority-and-retire-guard.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-11-voice-character-lookup-contract.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-11-voice-retire-guard-race-accepted.md"
related_docs:
  - "../raw/2026-09-08-character-voice-id-uuid.md"
  - "../raw/2026-09-11-character-voice-authority-and-retire-guard.md"
  - "../raw/2026-09-11-voice-character-lookup-contract.md"
  - "../raw/2026-09-11-voice-retire-guard-race-accepted.md"
  - "ADR-0025-character-voice-language.md"
  - "ADR-0020-conversation-progression-ownership.md"
  - "ADR-0007-s3-media-key-structure.md"
verification: "corroborated"
created_at: "2026-09-08"
updated_at: "2026-09-23"
review_after: "2026-12-08"
---
# Context

> 2026-09-23 [ADR-0025](ADR-0025-character-voice-language.md)로 대체되었다. `character.voice_id`는 이제 `character_voice` 묶음 id이고 언어별 Voice UUID는 `character_voice_language`에 있다. 아래 retire 가드 계약(경로·응답)은 그대로 살아 있고 조회 기준만 새 표로 옮겨갔다. NULL의 뜻도 바뀌었다(자막만 → 위임 통화 409).

캐릭터의 목소리는 백오피스 voice-svc가 발급하고 제품 voice-svc에 발행된 영구 Voice UUID로 정해진다(제품 voice-svc는 발행본을 등록해 합성에 쓴다). 그 UUID는 통화 세션을 열 때 api-svc가 읽어 chat-svc에 싣고, chat-svc가 run에 pin해 발화 접수의 `voice_id`로 나른다. 매핑의 정본이 api-svc라는 원칙은 2026-08-19에 정해졌고(voice-svc는 매핑을 갖지 않는다), 값이 세트 이름에서 UUID로 바뀐 것은 2026-09-02다.

그런데 그 값을 담는 자리는 세트 시절 구조 그대로였다. `voice` 표(`id`·`description`·`voice_set`)에 캐릭터마다 자리표시자 행이 1:1로 붙고, `character.voice_id`(BIGINT FK)가 그 행을 가리키며, 실제 UUID는 이름이 거짓말하는 `voice_set` 컬럼에 있었다.

# Problem

- `voice` 표는 정보를 더하지 않는 순수 간접층이다. 캐릭터 8행에 성우 8행이 1:1로 붙고, 전부 같은 UUID를 들며, `description`은 "{handle} default voice"라는 자동 문구다.
- 런타임 소비자는 세션 오픈 시 UUID를 조회하는 함수 하나뿐이고, 공개 API 어디에도 노출되지 않는다.
- 컬럼 이름(`voice_set`)과 세션 키(`voiceSet`)가 값의 뜻(Voice UUID)을 말하지 않아 주석으로 방어하고 있었다.

# Decision Constraints

- NULL의 뜻("이 캐릭터의 통화는 음성 없이 자막만")과 조회 실패를 삼키는 계약은 유지한다 — 매핑 조회가 통화를 깨면 안 된다.
- voice-svc는 다른 DB이므로 FK를 걸 수 없다.
- api-svc와 chat-svc의 CD는 독립이라 세션 키 이름 변경은 소비자(chat-svc)가 먼저 두 이름을 받아야 한다.
- 새 캐릭터의 처음 값은 시드 번들이 싣고, 이후 정본은 api-svc DB다(스키마는 모양만 정의한다). 배포마다 도는 `python -m scripts.seed load`는 기존 행을 덮지 않는다.

# Decision

- `voice` 표를 지우고 `character.voice_id`가 voice-svc Voice UUID를 직접 든다. 컬럼 이름은 그대로, 타입은 `sa.Uuid(as_uuid=True)`, nullable, FK·인덱스 없음(조인이 없다). 캐릭터당 값은 하나이고 유일 제약은 없다(여러 캐릭터가 같은 Voice를 쓸 수 있다).
- 마이그레이션 `060_character_voice_uuid`는 `voice.voice_set`이 UUID 모양인 행만 백필하고 나머지는 NULL로 둔다. downgrade는 `voice` 표와 정수 컬럼의 모양만 되살리고 값은 복구하지 않는다.
- 세션 오픈 본문의 키는 `voiceSet` → `voiceId`. chat-svc가 두 이름을 모두 받는 커밋을 먼저 배포한 뒤 api-svc를 배포하고, 그 다음 chat-svc가 옛 이름 폴백을 지운다.
- 시드 번들의 `character` 블록이 `voice_id`를 UUID 문자열로 싣는다. `voice` 블록과 `SEED_TABLES`의 `voice`는 없어진다.
- backoffice 미러(`backoffice/api-svc`)는 같은 날 `Voice` 모델을 지우고 `voiceId`를 UUID 또는 null로 받는다. 자리표시자 행 생성은 사라진다. 운영자는 어드민 `POST /api/v1/admin/characters`와 `PATCH /api/v1/admin/characters/{character_id}`의 `voiceId`로 값을 넣거나 바꾼다(`null`은 음성 해제).

## Voice Usage Lookup For The Retire Guard

2026-09-11 사용자가 승인한 계약이다. 사용 중인 Voice의 retire를 막기 위해 백오피스 voice-svc가 사용처를 묻는 경로를 정한다.

- 경로: backoffice api-svc `GET /api/v1/admin/voices/{voice_id}/characters`. 기존 어드민 라우터(`/api/v1/admin`)에 있다. 매핑의 정본은 여전히 api-svc DB이고, 이 경로는 같은 DB를 읽는 백오피스 미러가 읽기 전용으로 노출한다.
- 인증: 기존 `require_admin` 의존성, 즉 `Authorization: Bearer <admin JWT>`. 토큰이 없거나 틀리면 401이다. chat-svc가 `API_SVC_ADMIN_TOKEN`으로 쓰는 것과 같은 방식의 자격이다.
- `voice_id`: UUID 경로 파라미터. UUID가 아니면 FastAPI 검증으로 422다. 어떤 캐릭터도 쓰지 않는 UUID는 404가 아니라 빈 목록이다.
- 200 본문은 아래 모양이다. `character.voice_id`가 그 UUID인 캐릭터 전부를 활성 여부와 무관하게 `id` 오름차순으로 담는다(꺼 둔 캐릭터도 다시 켜면 그 Voice로 통화한다). `name`·`handle` 컬럼은 nullable이라 옛 행이면 null이 올 수 있다.

```json
{"items": [{"id": 1, "name": "...", "handle": "..."}]}
```

- 조회는 id·name·handle만 고르는 SELECT 한 번이다. 단계와 chat-ready를 계산하는 캐릭터 목록 경로(`GET /api/v1/admin/characters`)를 재사용하지 않는다.
- 호출자 규칙(fail-closed): `items`가 비어 있지 않거나 호출 자체가 실패하면 백오피스 voice-svc는 retire를 막고, 운영자에게 api-svc 어드민에서 해당 캐릭터의 `voiceId`를 먼저 바꾸라고 안내한다.
- 구현 상태: 조회 경로는 backoffice 레포 `api-svc/`에 구현되어 로컬 `main`(`c9dae1b`)에 들어갔다(원격 푸시 전). 호출자(백오피스 voice-svc의 retire 차단)는 백오피스 voice-svc Python 통합 작업에서 구현한다.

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
- raw: [2026-09-11 character voice authority and retire guard](../raw/2026-09-11-character-voice-authority-and-retire-guard.md) — 값의 정본 표현 정정과 retire 차단 방향의 사용자 결정.
- raw: [2026-09-11 voice character lookup contract](../raw/2026-09-11-voice-character-lookup-contract.md) — retire 가드용 사용처 조회 경로의 사용자 승인 계약.
- 코드: `app/services/character/chat_svc.py`의 `_voice_id_for`, `alembic/versions/060_character_voice_uuid.py`, `tests/migrations/test_character_voice_uuid_migration.py`
- 시드: `data/seed/content.json` `character` 블록 7행의 `voice_id`
- 시드 적재: `scripts/seed.py` `load`는 `--replace`가 없으면 PK가 이미 있는 행을 내용 비교 없이 건너뛰고 없는 행만 넣는다. deployments 레포 `deployments/dev/api-svc.yaml`의 `seed` 잡이 배포마다 이 명령을 돌린다.
- UUID 발급: backoffice 레포 `voice-svc/backoffice/backend/store/pg-voices.mjs`의 `createVoice`가 `randomUUID()`로 Voice id를 만든다.
- 사용처 조회(backoffice 로컬 `main` `c9dae1b`): backoffice 레포 `api-svc/app/api/routes/admin.py`의 `list_voice_characters`, `api-svc/app/services/character/ledger.py`의 `list_characters_using_voice`, `api-svc/tests/routes/test_admin.py`의 `test_voice_characters_*`.

# Accepted Downsides And Technical Debt

- 060이 `voice` 표를 지운 뒤 옛 태스크가 도는 창에서 `_voice_set_for`가 예외를 삼켜 None을 돌려주므로 그 창에 열린 세션은 자막 폴백이다(dev만, 태스크 교체로 회복).
- downgrade는 값을 복구하지 못한다. 필요하면 060 이전 시드 번들(git 이력)에서 `voice` 표를 다시 채운다. 어드민에서 바꾼 값은 번들에 없으므로 시드로 되살아나지 않는다.
- `voiceId` 존재 검증은 아직 없다. api-svc와 backoffice api-svc 모두 제품 voice-svc `POST /voices/validate`를 호출하지 않는다.
- 번들의 `voice_id` 값을 고쳐도 이미 있는 캐릭터 행에는 배포로 반영되지 않는다. 기존 캐릭터는 어드민에서 바꿔야 한다.
- 사용처 조회와 retire 사이에는 잠금이 없다(매핑과 Voice 원장이 서로 다른 DB에 있다). 조회 직후 어드민에서 그 Voice를 새로 지정하면 retire가 통과할 수 있다. 운영자가 같은 Voice를 동시에 다루는 일은 드물어 알려진 한계로 감수한다(2026-09-11 사용자 결정). 그런 캐릭터는 retire된 Voice를 가리키므로 통화 음성이 실패할 수 있고, 캐릭터의 `voiceId`를 바꾸거나 그 Voice를 다시 publish하면 회복된다.
- 백오피스 voice-svc 에 **하드 삭제**(`DELETE /voices/:id`, 2026-09-23)가 생겼다. 같은 사용처 가드를 같은 순서로 거치지만, 위의 경합 창에 걸린 캐릭터는 "다시 publish 해서 회복" 이 더는 없다 — 제품 voice-svc 의 행과 버전 이력이 사라진다. 회복은 캐릭터의 `voiceId` 를 바꾸는 것뿐이다. 발행된 적 있는 Voice 는 retire 를 거쳐야만 지울 수 있어 창이 두 번 열리지만, 가드는 살아 있는 캐릭터↔Voice 매핑(ADR-0025 이후 `character_voice_language`)만 보므로 chat-svc `chapter_runs.voice_id` 의 과거 pin 은 죽은 UUID 로 남는다(통화는 자막 폴백). 존재 검증이 없는 것은 그대로다 — 죽은 Voice UUID 를 아무것도 감지하지 않는다.

# Must Preserve

- `voiceId`가 None이면 세션은 열리고 통화는 자막만 나온다. 매핑 조회 실패는 삼키고 None으로 처리한다.
- 매핑의 정본은 api-svc DB의 `character.voice_id`다. 시드 번들은 새 캐릭터의 처음 값만 싣고, 배포의 seed load는 기존 행을 덮지 않는다. 시드 테이블을 비우는 `--replace`는 배포에 쓰지 않는다. chat-svc는 검증 없이 pin만 하고, voice-svc는 `voice_id` 직접 지정만 받는다.
- 배포 순서: chat-svc(두 이름 수용) → api-svc(060·`voiceId`) → chat-svc(폴백 제거).
- retire 가드는 fail-closed다. 사용처 조회가 실패하면 retire를 허용하지 않는다. 사용처 조회는 비활성 캐릭터도 포함한다.

# Reconsider When

- 캐릭터마다 여러 목소리(상황별·사용자 선택)가 필요해질 때 — 그때는 매핑 표가 다시 필요하다.
- voice-svc가 같은 DB로 합쳐져 FK를 걸 수 있게 될 때.
- 사용처 조회와 retire 사이의 경합이 실제로 문제를 일으킬 때 — 그때는 retire 전 재확인이나 어드민 쪽 지정 시 발행 상태 확인을 검토한다.

# Related Code And Documents

- `app/models/character/character.py`, `app/services/character/chat_svc.py`
- `alembic/versions/060_character_voice_uuid.py`, `tests/migrations/test_character_voice_uuid_migration.py`
- `docs/erd.html`, `docs/erd-diagram.html`, `docs/character-onboarding.md`
- chat-svc `docs/deployment/platform-api-chat-contract.md`(세션 body `voiceId`)
- backoffice 레포 `api-svc/README.md`(사용처 조회 엔드포인트 한 줄)

# Open Questions

- 캐릭터별 Voice 발행 시점.
- 시드 번들 갱신 절차는 2026-09-11에 해소됐다. 번들은 새 캐릭터의 처음 값만 정하고, 기존 캐릭터의 값은 어드민으로 바꾼다(배포 seed load는 기존 행을 덮지 않는다).
- 사용처 조회 경로는 2026-09-11에 해소됐다. Decision의 "Voice Usage Lookup For The Retire Guard" 계약을 따른다. 남은 것은 백오피스 voice-svc의 retire 차단(호출자) 구현이다.
- `POST /voices/validate` 존재 검증을 도입할지는 정하지 않았다.
