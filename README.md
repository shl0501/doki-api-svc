# dokilabs-backend

dokilabs의 FastAPI 백엔드. FastAPI + SQLAlchemy 2.x(async) + PostgreSQL, uv로 관리한다.

## Quick Start — Docker (팀 공용)

Docker만 있으면 DB·마이그레이션·API가 한 번에 뜬다. 별도 Python 설치 불필요.

```bash
cp .env.example .env          # 환경변수 준비 (아래 참고해서 값 채우기)
docker compose up --build     # postgres + api 기동, 마이그레이션 자동 실행
```

- API: <http://localhost:8000>
- Swagger 문서: <http://localhost:8000/docs> (일반 API·관리자 API가 태그로 분리)
- 코드가 볼륨 마운트되어 저장 시 자동 리로드된다(개발용).
- 종료: `docker compose down` (DB까지 초기화하려면 `docker compose down -v`)

> `.env`는 git에 올라가지 않는다(비밀값 포함). 팀원마다 `.env.example`을 복사해 채운다.

## Quick Start — 로컬(uv)

```bash
uv sync                          # 의존성 설치 (.venv)
cp .env.example .env
docker compose up -d postgres    # PostgreSQL만 컨테이너로
uv run alembic upgrade head      # 마이그레이션
uv run uvicorn app.main:app --reload
```

## 환경변수 (.env)

| 키 | 설명 |
|---|---|
| `POSTGRES_*` | DB 접속. Docker Compose는 `POSTGRES_HOST=postgres`로 덮어쓴다. |
| `JWT_SECRET` | 액세스 토큰 서명 키. 운영에선 32자 이상 고유값 필수. |
| `ADMIN_PASSWORD` | 관리자 로그인 비밀번호. 비우면 관리자 로그인 비활성. |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | S3 업로드용 IAM 키. 비우면 미디어 API가 503. |
| `AWS_S3_BUCKET` / `AWS_S3_REGION` | S3 버킷·리전. |
| `CDN_BASE_URL` | CloudFront 도메인. 미디어 URL은 이 값으로 합성돼 응답에 담긴다. |
| `CORS_ORIGINS` | 웹 프론트 오리진(쉼표 구분). 네이티브 앱만 쓰면 비워도 됨. |

## 프론트엔드 연동

- **API base URL**: `http://localhost:8000` (배포 시 실제 도메인).
- **CORS**: 브라우저에서 호출하려면 프론트 오리진을 `CORS_ORIGINS`에 넣어야 한다. 기본값에 `localhost:3000`·`localhost:5173`이 들어있다.
- **인증**: 로그인 응답의 `access_token`을 이후 요청 헤더에 `Authorization: Bearer <token>`로 보낸다.
- **미디어 표시**: 미디어 응답의 `url` 필드가 **완성된 CDN URL**이다. 프론트는 CDN 도메인을 몰라도 되고 그 값을 `<img>`/`<video>`에 바로 쓴다.
- **API 계약**: `/docs`(OpenAPI)에서 전체 스키마 확인. 시각 문서는 `docs/api-spec.html`.

### 관리자 미디어 API (관리자 화면은 프론트가 구현)

```
POST   /api/v1/admin/login                                        { password } → { access_token }
GET    /api/v1/admin/characters/{characterId}/media?category=…    목록
POST   /api/v1/admin/characters/{characterId}/media               (form: category, file) 업로드
DELETE /api/v1/admin/characters/{characterId}/media/{assetId}?category=…   삭제
```

- `category`: `shorts` · `gallery` · `profile` · `reactions` · `chat` · `calls`
- 허용 형식: 이미지(png/jpeg/gif/webp) · 영상(mp4/quicktime/webm), 최대 50MB
- 캐릭터 목록은 공개 API `GET /api/v1/characters` 사용

## 테스트

```bash
uv run pytest
```

aiosqlite 인메모리 DB를 쓰므로 PostgreSQL 없이 실행된다.

## 구조

- `app/api` — 얇은 라우트(auth·characters·members·follows·shorts·gallery·conversations·credits·admin·health)와 응답 스키마
- `app/services` — 도메인 로직(auth·member·character·shorts·gallery·conversation·credit·storage)
- `app/models` — SQLAlchemy 모델(member·character·chatting·credit·gallery·media·shorts·video)
- `alembic/` — DB 마이그레이션
- `llmwiki/` — 아키텍처 결정(ADR)·도메인 규칙. 작업 전 `llmwiki/index.md` 라우팅 참고
- `docs/` — 시각 참조 문서(ERD·API 명세)
