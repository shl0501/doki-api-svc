# dokilabs backend2 ERD 설계

- 날짜: 2026-07-07
- 상태: 사용자 승인됨 (브레인스토밍 세션)
- 산출물: `docs/erd.html` — ERD 다이어그램 문서 (코드·마이그레이션 변경은 이 설계의 범위가 아님)

## 배경

backend2에는 구 백엔드에서 이관한 27개 테이블의 SQLAlchemy 모델과 alembic 마이그레이션 8개가 있다.
`docs/api-spec.html`(frontend2 분석 기반 API 명세)과 대조하면 스키마에 갭이 있다.
이 설계는 **이관 모델을 출발점으로 API 명세 갭만 보완하는 to-be ERD**(A안: 명세 커버 최소안)를 정의한다.

## 결정 사항

브레인스토밍에서 확정된 결정:

| # | 결정 | 선택 | 근거 |
|---|------|------|------|
| 1 | ERD 기준점 | 이관 모델 + API 갭 보완 (to-be) | 이관 자산 재사용, 명세 v1과 1:1 대응 |
| 2 | 산출물 | 다이어그램 문서만 (`docs/erd.html`) | 코드 반영은 별도 작업으로 분리 |
| 3 | 형식 | HTML (api-spec.html과 같은 스타일) | 브라우저에서 바로 열람 |
| 4 | 범위 | A안: 명세가 요구하는 갭만 | YAGNI — 댓글·출석체크·알림은 2차 |
| 5 | 숏츠 모델링 | `post.type='shorts'` 확장 | post_like·post_media 재사용, 신규 테이블 0개 |
| 6 | 게스트 식별 | `member.status='guest'` 값 규약 | 신규 테이블 없음, 게스트→회원 전환 시 같은 member id로 데이터 유지 |

## 스키마 변경 명세

기존 27개 테이블은 모두 유지한다. 변경은 아래 6건이 전부다.

### 신규 테이블 (1개)

**auth_session** — `POST /api/v1/auth/refresh`와 게스트 세션 대응

| 컬럼 | 타입 | 비고 |
|------|------|------|
| id | BIGINT PK | autoincrement |
| member_id | BIGINT FK → member.id | ON DELETE CASCADE, index |
| refresh_token_hash | VARCHAR(255) | 원문 저장 금지, 해시만 |
| expires_at | TIMESTAMPTZ | |
| created_at | TIMESTAMPTZ | |

게스트 세션도 동일 테이블을 사용한다 (게스트 = member.status='guest'인 회원의 세션).

### 컬럼 추가 (5개 테이블)

| 테이블 | 추가 컬럼 | 근거 |
|--------|-----------|------|
| post | `sound VARCHAR(255) NULL`, `comment_count INT DEFAULT 0` | 숏츠 = type='shorts' 행. comment_count는 집계값만 저장 (댓글 테이블은 2차 범위) |
| character | `is_online BOOLEAN DEFAULT false` | 캐릭터 목록·프로필의 online 표시 |
| chatting_history | `created_at TIMESTAMPTZ` | 히스토리 API의 시간순 커서 페이지네이션에 필수 |
| video_chatting_history | `created_at TIMESTAMPTZ` | 동일 |
| video_chatting | `status VARCHAR(20)` — 'requested'\|'active'\|'ended'\|'declined' | status='requested' → 대화 목록의 수신 통화 배너(urgent) 원천 |

### 값 규약 (스키마 변경 없음)

- `member.status`: `'active' | 'guest' | 'deleted'` — 게스트 식별. 기기 식별자는 기존 `member_device` 재사용.
- `post.type`: `'feed' | 'shorts'` — 피드/숏츠 구분. 좋아요·미디어는 post_like·post_media 공용.

### 유지 (변경 없음)

- **크레딧 도메인** (user_credit, credit_lot, credit_package, credit_history, payment): API 명세 커버 확인됨. payment.provider_payment_id가 IAP 중복 영수증 409 판정의 근거.
- **미디어 도메인** (media, file_store, voice): variant 구조로 충분.
- **갤러리 도메인** (gallery, gallery_like, gallery_media): v1 API에서 미사용. 용도 확정 전까지 변경 없이 유지, ERD에 "v1 미사용" 표기.
- member_auth (username/password): v1 API 미사용, 유지.

## 범위 제외 (2차)

- 댓글 테이블 (UI에 comment_count 표시만 존재, 상세 화면 미구현)
- 출석 체크(무료 크레딧), 알림(notification) 테이블
- gallery 도메인 정리·통합 (C안에서 검토했으나 채택 안 함)
- 이 설계의 코드 반영 (SQLAlchemy 모델 수정, alembic 마이그레이션 작성)

## 산출물 구성 (`docs/erd.html`)

- 도메인별 테이블 카드: 회원 / 캐릭터 / 채팅·영상통화 / 피드·숏츠 / 크레딧·결제 / 미디어 / 갤러리
- 각 테이블: 컬럼, PK/FK, FK 대상, UNIQUE 제약
- 신규·변경 항목 시각적 강조 (기존과 구분)
- API 명세(`docs/api-spec.html`)의 엔드포인트 ↔ 테이블 매핑 요약
- 값 규약(member.status, post.type, video_chatting.status) 명시
