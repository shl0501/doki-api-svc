# 새 캐릭터 온보딩

캐릭터 하나가 살아 움직이려면 두 저장소에 각각 한 벌씩 필요하다.

| 소유자 | 소유물 | 키 |
|---|---|---|
| backend2 `character` 테이블 | 원장: 이름·프로필·voice·미디어 | 숫자 id (내부) |
| chat-svc `data/` + publish | 페르소나·챕터 프롬프트·퀘스트·관계 프로필 | 슬러그 |

연결점은 `character.chat_character_id` 하나다. NULL 이면 위임하지 않는다
(로컬 LLM 폴백). chat-svc 는 backend2 의 숫자 id 를 모르고, backend2 는
프롬프트 내용을 모른다. 두 DB 사이에 FK 를 만들지 않는다.

## 절차

1. **저작** — relationship-quest-chat `data/` 에 페르소나·챕터·퀘스트·관계
   프로필을 저작한다. `docs/character-authoring/` 가이드를 따른다.
   퀘스트 JSON 의 `characterId` 가 곧 슬러그다.
2. **발행** — `relationship-quest-content publish && verify`.
   카탈로그(`GET /v1/characters`)에 슬러그가 보여야 다음 단계 의미가 있다.
3. **원장 등록** — backend2 `character` 에 행을 만들고
   `chat_character_id` 에 슬러그를 넣는다. 최소 필드면 된다 — 페르소나
   본문은 chat-svc 소유라 원장에 복사하지 않는다.
   마이그레이션 028(`chat_character_id` 컬럼)이 적용된 DB여야 한다(도커
   entrypoint는 자동 적용).
   예시: `backend2/scripts/seed_delegated_characters.sql`.
4. **스모크** — 슬러그로 세션을 열어 run 이 생기는지, backend2 로그에
   `chat_svc.turn_ok` 가 찍히는지 확인한다.

발행 없이 3번만 하면 매 턴 404 를 부른다. 순서를 지킨다.

## 소유권 결정 (ADR-0015 갱신)

관계 단계의 정본은 chat-svc journey 다. `member_character.stage` 는
미러(캐시)이고 내려가지 않는다(`max()` 원칙). ADR-0015 의 "로컬 stage 가
권위값" 조항은 위임 캐릭터에 한해 이 문서로 대체된다.
