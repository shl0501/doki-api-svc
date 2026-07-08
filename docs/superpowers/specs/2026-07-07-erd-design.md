# dokilabs backend2 ERD 설계

- 날짜: 2026-07-07 (v2 개정)
- 상태: 사용자 승인됨 (브레인스토밍 세션)
- 산출물: `docs/erd.html` — ERD 다이어그램 문서, `docs/api-spec.html` 동기 갱신 (코드·마이그레이션 변경은 범위 아님)

## 개정 이력

- **v1** (2026-07-07): 이관 27개 테이블 + API 갭 보완 (A안). 피드·숏츠를 post.type으로 통합.
- **v2** (2026-07-07): **제품 계획 변경 반영.** 제공 콘텐츠가 프로필·쇼츠·탐색(스와이프)·영상통화·채팅으로 확정되어 피드가 제외됨. 채팅과 영상통화는 하나의 로그를 공유. 프로필은 배경/아이콘 + 인스타그램 게시글형 갤러리.
- **v2.1** (2026-07-07, 코드 반영 중 정정): character_media·gallery_media는 기존 usage_type·content_order 재사용(신규 컬럼 불필요). 테이블명 오타 vedio_chatting → video_chatting을 마이그레이션 009에서 정정. 캐릭터 프로필 응답 post_count → gallery_count.

## 배경

backend2에는 구 백엔드에서 이관한 27개 테이블의 SQLAlchemy 모델과 alembic 마이그레이션 8개가 있다.
제품 v1의 제공 콘텐츠는 **프로필, 쇼츠, 탐색(스와이프), 영상통화, 채팅**이다.

- 대화 탭에서 영상통화를 제공하고, 아이콘 클릭으로 채팅에 진입한다.
- **영상통화와 채팅은 같은 채팅로그를 공유**하며, 통화 시작/종료 시점이 로그에 "------- 12:45 통화 시작 -------" 구분선으로 표시된다.
- 쇼츠 탭은 캐릭터 영상을 인스타그램 릴스처럼 연속 재생한다.
- 프로필 탭은 캐릭터 이름·정보(배경 사진, 원형 프로필 이미지)를 보여주고, 아래로 스와이프하면 인스타그램 게시글처럼 사진 갤러리가 나온다.

## 결정 사항

| # | 결정 | 선택 | 근거 |
|---|------|------|------|
| 1 | ERD 기준점 | 이관 모델 + 갭 보완 (to-be) | 이관 자산 재사용 |
| 2 | 산출물 | 다이어그램 문서만 | 코드 반영은 별도 작업 |
| 3 | 형식 | HTML (api-spec.html과 같은 스타일) | 브라우저 열람 |
| 4 | 범위 | 명세가 요구하는 갭만 (YAGNI) | 댓글 상세·출석체크·알림은 2차 |
| 5 | 게스트 식별 | `member.status='guest'` 값 규약 | 신규 테이블 없음, 전환 시 데이터 유지 |
| 6 | 쇼츠 저장 (v2) | **전용 shorts 테이블** — post 3종 삭제 | 피드 제외로 post 재사용 근거 소멸, 제품↔스키마 1:1 |
| 7 | 통화 마커 (v2) | **chatting_history에 시스템 메시지 행** | 단일 테이블 커서 페이지네이션 유지, 클라는 message_type만 보고 구분선 렌더 |
| 8 | 프로필 사진 (v2) | **character_media 확장(role·sort_order) + gallery 재활용** | 고정 슬롯(아이콘·배경)과 게시글형 갤러리의 성격이 달라 분리 |

## 스키마 명세 (v2 기준, 총 26개 테이블)

### 삭제 (이관 27개 중 4개)

- `post`, `post_like`, `post_media` — 피드 제외, 쇼츠는 전용 테이블로
- `video_chatting_history` — 통화 중 대화도 공용 로그(chatting_history)에 기록

### 신규 테이블 (3개)

**auth_session** — `POST /auth/refresh`·게스트 세션 (v1 결정 유지)

| 컬럼 | 타입 |
|------|------|
| id | BIGINT PK |
| member_id | BIGINT FK → member.id, CASCADE, idx |
| refresh_token_hash | VARCHAR(255) — 해시만 저장 |
| expires_at / created_at | TIMESTAMPTZ |

**shorts** — 쇼츠 영상

| 컬럼 | 타입 |
|------|------|
| id | BIGINT PK |
| character_id | BIGINT FK → character.id, idx |
| caption | TEXT |
| sound | VARCHAR(255) |
| media_id | BIGINT FK → media.id (영상 1개) |
| like_count / comment_count | INT DEFAULT 0 (댓글 테이블은 2차) |
| created_at | TIMESTAMPTZ |

**shorts_like** — id PK, member_id FK, shorts_id FK, **UNIQUE(member_id, shorts_id)**

### 컬럼 추가·변경 (6개 테이블)

| 테이블 | 변경 | 근거 |
|--------|------|------|
| chatting_history | `message_type` 값 규약 'text'\|'call_start'\|'call_end', `sender_type`에 'system' 추가, `video_chatting_id BIGINT FK NULL` 추가, `created_at TIMESTAMPTZ` 추가 | 채팅+통화 공용 로그. 통화 시작/종료 시 서버가 시스템 행 삽입 → 단일 쿼리로 시간순 로그 완성 |
| video_chatting | `status VARCHAR(20)` — 'requested'\|'active'\|'ended'\|'declined' 추가 | 세션 기록(started_at/ended_at)은 유지 — 마커 행의 시간 원천, 수신 통화 배너 |
| character | `is_online BOOLEAN DEFAULT false` 추가 | 목록·프로필 online 표시 |
| character_media | 스키마 변경 없음 — 기존 usage_type('avatar'\|'banner'\|'profile_video' 값 규약)·content_order 재사용 | 프로필 고정 슬롯 |
| gallery | `caption TEXT`, `created_at TIMESTAMPTZ` 추가 | 인스타그램 게시글형 사진첩으로 정식 편입 (v1 미사용 → v2 프로필 하단 갤러리) |
| gallery_media | 스키마 변경 없음 — 기존 content_order 재사용 | 게시글 내 사진 순서 |

### 값 규약

- `member.status`: 'active' | 'guest' | 'deleted'
- `chatting_history.sender_type`: 'user' | 'character' | 'system'
- `chatting_history.message_type`: 'text' | 'call_start' | 'call_end'
- `video_chatting.status`: 'requested' | 'active' | 'ended' | 'declined'
- `character_media.usage_type`: 'avatar' | 'banner' | 'profile_video'

### 유지 (변경 없음)

- 회원·인증: member_social_auth, member_device, member_auth(v1 미사용), member_character
- 캐릭터: character_follow (프로필의 팔로워 수·팔로우 버튼 전제 — UNIQUE(member_id, character_id))
- 채팅: chatting_room(대화 탭 목록의 원천), chatting_media
- 크레딧: user_credit, credit_lot, credit_package, credit_history, payment (payment.provider_payment_id UNIQUE 권장)
- 미디어: media, file_store, voice
- gallery_like: 갤러리 게시글 좋아요로 유지

## Phase A API 반영 (2026-07-08, feature/phase-a-apis)

인프라-light CRUD API 16개 구현 과정에서 스키마에 반영된 사항 (계획: `docs/superpowers/plans/2026-07-08-phase-a-crud-apis.md`):

- **member.email 추가**(마이그레이션 010) — 소셜 로그인 이메일 저장. `member_social_auth.social_account`는 provider sub(고정 식별자)를 담고 `UNIQUE(social_type, social_account)`가 로그인 upsert 키. 로그인이 stateless 해시에서 DB 영속화로 전환됨(실제 Member PK 발급 + auth_session refresh 토큰).
- **UNIQUE 제약 정합**(마이그레이션 011·012) — `gallery_like(member_id, gallery_id)`, `user_credit(user_id)`를 shorts_like·character_follow와 맞춰 추가. 좋아요 중복·지갑 다중화 방지.
- **값 규약 사용 확정** — video_chatting.status='requested'가 대화 목록 urgent(수신 통화 배너), 'active'가 진행 중. chatting_history의 call_start/call_end 시스템 마커로 통화 구분선. total_follower·shorts.like_count는 원자적 델타 UPDATE 캐시(gallery는 매 조회 COUNT).
- 마이그레이션 head: **012_user_credit_unique**.

## 범위 제외 (2차)

- 댓글 테이블 (shorts.comment_count 집계값만)
- 출석 체크(무료 크레딧), 알림(notification)
- 이 설계의 코드 반영 (모델 수정, alembic 마이그레이션)

## 산출물 구성

- `docs/erd.html`: 도메인별 테이블 카드(회원/캐릭터·프로필/채팅·영상통화/쇼츠/크레딧·결제/미디어/갤러리), 신규·변경 강조, API↔테이블 매핑, 값 규약
- `docs/api-spec.html` 동기 갱신: 피드 엔드포인트 제거, 갤러리·통화 라이프사이클 엔드포인트 추가, 통합 로그 스키마 반영
