---
schema_version: "llmwiki-1.0"
id: "ADR-0012"
type: "decision"
title: "Call Video Roles via play_type (idle / speaking / reaction)"
description: "Distinguish call videos by playback role with character_video.play_type, reusing emotion as idle mood, and serve them grouped via GET /characters/{id}/call-videos"
status: "superseded"
superseded_by: "ADR-0014-character-clip-asset-placement.md"
owners:
  - "TBD"
tags:
  - "schema"
  - "video"
  - "call"
  - "migration"
applies_to:
  - "app/models/character/character_video.py"
  - "app/services/character/video.py"
  - "app/api/routes/characters.py"
  - "alembic/versions/018_add_character_video_play_type.py"
  - "alembic/versions/019_add_character_video_mood_from.py"
source_refs:
  - kind: "human"
    ref: "사용자 요청 — 통화 영상을 반응·TTS발화·디폴트(무드별 루프) 3종으로 구분"
related_docs:
  - "ADR-0003-erd-v2-restructure.md"
  - "ADR-0011-character-profile-fields.md"
verification: "corroborated"
created_at: "2026-07-20"
updated_at: "2026-07-20"
review_after: "2027-01-20"
---
> ⚠️ Superseded by [ADR-0014](ADR-0014-character-clip-asset-placement.md). 재생 역할(idle·speaking·reaction)
> 개념은 살아 있으나 저장 구조와 무드 축이 모두 바뀌었다. 아래 본문은 당시 결정을 남긴 기록이며
> 현재 동작이 아니다. 통화 영상 작업은 ADR-0014와 `app/services/character/playback.py`를 기준으로 한다.
>
> | | 본 문서(ADR-0012) | 현재(ADR-0014) |
> |---|---|---|
> | 테이블 | `character_video.play_type` | `character_clip` + `character_clip_slot.play_type` |
> | 재생 역할 | idle·speaking·reaction | idle·speaking·reaction·**followup** |
> | 무드 축 | `emotion` 재사용(neutral·happy·bad) | `ClipMood` **good/bad 2분법** |
> | 조회 API | `GET /characters/{id}/call-videos` | `GET /characters/{id}/call-clips` |
>
> `character_video`에 남은 데이터는 2026-07-20에 등록된 캐릭터 2의 idle 영상 9건뿐이고
> 이후 추가되지 않았다. 재생 계획을 세우던 `plan_playback`은 2026-09-29에 지웠다.

# Context

영상통화 화면(통화 = 채팅 응답 영상 재생, ADR-0003)은 상황에 따라 세 종류 영상을 전환한다: 사용자 메시지 반응, TTS 발화, 그리고 아무 일 없을 때의 디폴트(듣는) 영상. 디폴트 영상은 무드(좋음/무표정/나쁨)별로 여러 개를 이어서 루프한다. 기존 `character_video`는 `context`(reactions·chat·calls)만 있어 이 재생 역할을 구분하지 못했다.

# Problem

통화 영상을 재생 역할(idle·speaking·reaction)로 구분해 저장·조회해야 한다. 특히 디폴트(idle) 영상은 무드별 풀로 묶어 이어서 재생할 수 있어야 한다.

# Decision Constraints

- 통화는 실시간이 아니라 저장된 영상을 상황에 맞춰 재생(ADR-0003). iOS `CallSessionVideoPlayerView`가 대기(idle) 영상 루프 + 응답 재생 구조를 이미 가진다.
- 디폴트 영상은 무드당 여러 개, 이어서 루프. 무드는 대화 상태로 런타임에 결정.

# Decision

- **`character_video.play_type` 추가**: `idle` | `speaking` | `reaction`. None이면 통화 재생 대상 아님(일반 카탈로그).
- **emotion을 무드로 재사용**: idle 영상은 `emotion`(happy·neutral·bad …)으로 그룹핑. reaction의 emotion은 표정.
- **speaking은 무드 전환**: speaking 영상은 '시작 무드 → 도착 무드' 전환(예: neutral→happy)이다. `mood_from`(시작)·`emotion`(도착) 두 필드로 저장한다(마이그레이션 019). 서로 다른 3무드의 순서쌍 = 6종. idle 무드 M에서 speaking(mood_from=M, emotion=N) 재생 후 idle N으로 전환한다.
- **reaction 매칭**: 기존 `triggers[]` 사용.
- **재생 API**: `GET /api/v1/characters/{id}/call-videos` — `idle`(무드→영상 풀 dict)·`speaking`(목록)·`reaction`(목록, triggers 포함)으로 묶어 반환. `is_active=true`·play_type 설정 행만.
- **admin**: 카탈로그 업로드·수정에 play_type(+emotion 무드) 입력.

# Decision Rationale

- play_type은 context(표면)와 직교하는 재생 역할이라 별도 컬럼이 명확하다. context 값 오버로딩(call_idle 등)보다 의미가 깔끔하다.
- emotion이 이미 감정/무드 축이라 idle 무드로 재사용하면 새 컬럼이 불필요하다.
- API가 무드별로 묶어주면 클라는 현재 무드 풀을 그대로 이어 재생하고, TTS 시 speaking, 메시지 시 reaction으로 전환만 하면 된다.

# Alternatives Considered

- context 값으로 인코딩(`call_idle`·`call_speaking`·`call_reaction`).
- 무드 전용 컬럼(`mood`) 신설.
- 재생 역할별 별도 테이블.

# Why Alternatives Are Not Selected Now

context 인코딩은 표면과 역할을 한 컬럼에 섞어 의미가 흐려진다. mood 전용 컬럼은 emotion과 중복이다. 별도 테이블은 character_video와 1:1 성격이라 조인만 늘린다.

# Evidence

- 마이그레이션 `018_video_play_type`가 컬럼을 추가(라이브 적용, `alembic_version=018_video_play_type` 확인).
- `GET /characters/{id}/call-videos`가 라이브에서 빈 그룹·404 정상 응답.
- `tests/routes/test_call_videos.py` — 무드별 idle 풀(neutral 폴백)·speaking·reaction(triggers)·play_type 미지정 제외·404 검증(147 passed).

# Accepted Downsides And Technical Debt

- 무드 전환·speaking↔idle 오케스트레이션은 클라이언트(iOS) 몫이다. 서버는 카탈로그만 제공한다.
- reaction 매칭(triggers→영상 선택)·무드 판정은 아직 서버가 하지 않는다(향후 LLM·감정 분석 연동 여지).
- downgrade는 컬럼만 제거(값 데이터 유실).

# Must Preserve

- play_type enum: `idle`·`speaking`·`reaction`. idle의 무드 기본값은 `neutral`(emotion None).
- `/call-videos`는 `is_active=true` + play_type 설정 행만 노출.

# Reconsider When

- 서버가 무드 판정·reaction 선택까지 맡게 될 때.
- speaking 영상과 TTS 세그먼트를 서버에서 미리 페어링해야 할 때.

# Related Code And Documents

- `app/models/character/character_video.py`(`CallVideoType`), `app/services/character/video.py`(`call_videos`)
- `app/api/routes/characters.py`(`/call-videos`), `app/api/schemas/call_video.py`
- `alembic/versions/018_add_character_video_play_type.py`
- [ADR-0003 ERD v2](ADR-0003-erd-v2-restructure.md)(통화=영상 재생), [ADR-0010 Media Tagging](ADR-0010-media-tagging-and-profile-usage.md)

# Open Questions

- 없음.
