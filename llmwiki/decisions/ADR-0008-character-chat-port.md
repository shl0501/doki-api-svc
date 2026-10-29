---
schema_version: "llmwiki-1.0"
id: "ADR-0008"
type: "decision"
title: "Character Chat Core Port — Hybrid Lift From Research Repo, No Runtime Dependency"
description: "Port the validated persona-chat core (v9 persona + turn planner + renderer + prompt builder) into backend2 as first-class async code, with LLM-success-gated persistence and a DEBUG-only dev member fallback"
status: "superseded"
superseded_by: "ADR-0020-conversation-progression-ownership.md"
owners:
  - "johnhuh619"
tags:
  - "chat"
  - "persona"
  - "llm"
  - "architecture"
applies_to:
  - "app/services/character_chat"
  - "app/api/routes/conversations.py"
source_refs:
  - kind: "raw"
    path: "llmwiki/raw/2026-09-29-local-generation-removal.md"
  - kind: "raw"
    path: "llmwiki/raw/2026-09-08-legacy-persona-loader-cleanup.md"
  - kind: "human"
    ref: "이식 방향·범위 확정 대화 (2026-07-14~15) — poc 무의존, 하이브리드 이식, 로그인 스킵"
  - kind: "raw"
    path: "llmwiki/raw/2026-07-15-task-7-debug-gate-review.md"
  - kind: "code"
    path: "docs/superpowers/specs/2026-07-15-character-chat-port-design.md"
related_docs:
  - "ADR-0006-pragmatic-layered.md"
  - "ADR-0009-reply-bubble-segmentation.md"
  - "../contracts/CONTRACT-0001-conversation-send-message.md"
verification: "corroborated"
created_at: "2026-07-15"
updated_at: "2026-10-29"
review_after: "2027-01-15"
---
# Superseded

대사는 chat-svc 가 만든다([ADR-0020](ADR-0020-conversation-progression-ownership.md)). 이 문서가 이식한 페르소나·플래너·렌더러·프롬프트 빌더와 로컬 LLM 완성은 그 뒤로 도달할 수 없는 코드였고, 2026-09-29 사용자 승인으로 지웠다. `app/services/character_chat` 에 남은 것은 통화 클립 선택이 쓰는 `llm` 클라이언트뿐이다. 위임 경로의 `send_message` 는 2026-10-29 비스트림 `POST /messages` 은퇴와 함께 지웠다([CONTRACT-0001](../contracts/CONTRACT-0001-conversation-send-message.md)). 근거는 [제거 기록](../raw/2026-09-29-local-generation-removal.md)에 있다.

아래는 당시 결정의 기록이다. 그 가운데 두 가지는 지금도 유효하다. 영속화는 대사를 얻은 뒤에만 하고, 인증 없는 요청의 dev 회원 폴백은 `DEBUG` 에서만 열린다.

# Current Implementation Note

2026-09-08 사용자 승인에 따라 미사용 파일 로더를 제거했다. 아래 이식 결정은 당시의
기록이며, 현재 로컬 채팅 코드의 페르소나와 카드는 `persona/from_character.py`가 DB의
캐릭터 행에서 생성한다. `persona/loader.py`, `card_loader.py`, `Settings.character_data_dir`는
제거했고 Vivian JSON 두 개는 `tests/fixtures/characters`로 옮겨 회귀 테스트에만 사용한다.
파일 부재로 인한 운영 로더 오류에 관한 아래 과거 제약도 더 이상 적용되지 않는다.
근거는 [정리 기록](../raw/2026-09-08-legacy-persona-loader-cleanup.md)에 보관한다.

# Context

캐릭터 채팅의 응답 품질(페르소나 유지, 상황 맞춤 발화)은 개인 연구 레포 character-chat-poc에서
프롬프트 변형 실험과 턴 쌍대 judge로 검증을 마쳤다(poc ADR-0009/0010). backend2는 팀 레포이고
poc는 개인 레포라, 팀 빌드가 개인 레포에 의존해서는 안 된다.

# Problem

검증된 채팅 코어를 backend2로 가져오는 방식과, 기존 스키마(`chatting_room`/`chatting_history`)·
인증·트랜잭션 관례와의 통합 규약을 정한다.

# Decision Constraints

- poc에 대한 패키지/경로/서브모듈 의존 금지 — 팀 빌드는 자기완결이어야 한다.
- 신규 테이블·마이그레이션 없이 기존 채팅 스키마를 재사용한다.
- 로그인 미연동 단계에서 시뮬레이터 테스트가 가능해야 하되, 운영에서 인증 우회가 열리면 안 된다.

# Decision

**하이브리드 이식**을 채택한다.

1. **순수 도메인은 verbatim lift** — persona 렌더러/spec/drift, PromptBuilder, 카드 로더는
   poc 원본에서 임포트 경로 치환 + 출처 주석 1줄만 바꿔 복사한다(로직 무수정, normalized diff 0 검증).
   이후 poc 개선 반영은 수동 재이식이며 자동 sync는 두지 않는다.
2. **오케스트레이션·인프라는 재작성** — `send_message`(async), TurnPlanner(async, 실패 시
   DEFAULT_PLAN degrade·예외 무전파), AsyncOpenAI 호환 LLM 클라이언트(gemini/grok/solar/openai
   base_url 스위칭 + 키 부재 시 stub 폴백)는 backend2 관례(ADR-0006 계층)로 새로 작성한다.
3. **영속화 invariant** — user/assistant 턴 저장은 chat LLM 성공 이후에만 수행한다. LLM 실패는
   502이며 이력 0행(유저 턴 포함)이라 클라이언트 재시도에 중복이 없다. commit은 라우트 단 1회.
4. **인증(현 단계)** — 토큰이 있으면 해당 member, 없으면 `DEBUG=true`에서만 dev 멤버
   (`dev@dokilabs.local`) get-or-create 폴백. `DEBUG=false` + 무토큰은 401이며 회귀 테스트로 고정한다.
5. **이식 경계** — "poc 기본 설정으로 채팅 1턴에 실제 실행되는 코드"만 이식한다. 메모리/recall/
   relationship/skills/world/컨텍스트 압축(poc에서도 기본 off)과 평가·저작 도구는 제외한다.

# Why Selected

- lift는 검증된 품질을 그대로 보존하고(렌더러·프롬프트는 실험으로 튜닝된 산출물), 재작성 범위를
  트랜잭션·에러 경계 같은 backend2 고유 관심사로 좁힌다.
- 개인 레포 의존이 없어 팀 CI·온보딩이 자기완결이다.

# Alternatives Considered

- **poc를 path/submodule 의존으로 참조**: 팀 빌드가 개인 레포에 의존 — 기각.
- **vendor 복사 + 자동 sync 스크립트**: "복사본 무수정" 규율 유지 비용 대비, poc가 연구 단계라
  안정화 전 자동 추종의 이득이 작음 — 기각(안정화 후 재검토 가능).
- **로컬 HTTP 프록시(poc 서버를 업스트림으로)**: 팀 레포가 개인 로컬 서버에 런타임 의존 — 기각.

# Evidence

- 단위/통합 119 passed (LLM 실패 무저장 invariant, DEBUG=False 401 게이트 회귀 테스트 포함).
- E2E: 안드로이드 에뮬레이터에서 실 gemini 응답 수신·멀티턴 컨텍스트 확인 (planner ~900ms
  비-degrade, 생성 8~15s).
- lift 파일 전수 normalized-diff 0 (태스크 리뷰 기록: `.superpowers/sdd/progress.md`).

# Downsides / Debt

- poc 개선이 자동 유입되지 않는다 — 재이식은 수동이며, lift 파일에 로컬 수정이 들어가는 순간
  재이식 비용이 급증한다(수정 금지 규율 필요).
- lift된 표면 중 일부는 현재 미사용이다(메모리/relationship 프롬프트 섹션 등) — 의도된
  trade-off로, 후속 기능 이식 시 사용된다.
- persona 파일이 없는 캐릭터가 시드되면 로더가 raw `FileNotFoundError`로 500을 낸다(현재는
  vivian 단일 캐릭터라 도달 불가) — 두 번째 캐릭터 전 방어 필요.

# Reconsideration Conditions

- poc 코어가 안정화 선언되면 자동 sync 방식 재검토.
- 캐릭터가 2개 이상이 되면 persona 파일 로더 방어·시드 확장·핸들 계약
  (CONTRACT-0001 참고)을 함께 처리한다.
- 로그인 연동 시 dev 폴백 경로의 제거 또는 스테이징 한정 재검토.

# Open Questions

- planner 모델 전환(grok → gemini flash)은 poc 레포 별도 스펙에서 검토 중 — 확정 시 env만 변경.
