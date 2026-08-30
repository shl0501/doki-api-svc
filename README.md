# api-svc

dokilabs의 유일한 `api-svc` 소스다. FastAPI + SQLAlchemy 2.x(async) + PostgreSQL을 uv로 관리한다.
배포와 로컬 초기화 모두 `alembic upgrade head`를 먼저 실행한 뒤
`python -m scripts.seed load`로 통합 콘텐츠를 적재한다.

## Quick Start — Docker (팀 공용)

Docker만 있으면 DB·마이그레이션·API가 한 번에 뜬다. 별도 Python 설치 불필요.

```bash
cp .env.example .env          # 환경변수 준비 (아래 참고해서 값 채우기)
docker compose up --build     # postgres + api 기동, 마이그레이션 자동 실행
docker compose exec api python -m scripts.seed load   # 캐릭터·미디어 등 콘텐츠 시드 적재
```

- API: <http://localhost:8000>
- Swagger 문서: <http://localhost:8000/docs> (일반 API·관리자 API가 태그로 분리)
- 코드가 볼륨 마운트되어 저장 시 자동 리로드된다(개발용).
- 종료: `docker compose down` (DB까지 초기화하려면 `docker compose down -v`)
- 마이그레이션은 `migrate` 원샷 서비스가 돌린다(API 컨테이너가 아니다). 운영에서도 같은
  모양이다 — 컨테이너가 뜰 때마다 DDL이 도는 것을 막기 위해 배포 직전 일회성 작업으로 분리했다.

> `.env`는 git에 올라가지 않는다(비밀값 포함). 팀원마다 `.env.example`을 복사해 채운다.

## Quick Start — 로컬(uv)

```bash
uv sync                          # 의존성 설치 (.venv)
cp .env.example .env
docker compose up -d postgres    # PostgreSQL만 컨테이너로
uv run alembic upgrade head      # 마이그레이션
uv run python -m scripts.seed load  # 콘텐츠 시드 적재
uv run uvicorn app.main:app --reload
```

## 시드 데이터 (팀원이 같은 콘텐츠로 시작하기)

마이그레이션은 빈 테이블만 만든다. 캐릭터·챕터·미디어·클립·갤러리·쇼츠 같은 **콘텐츠 데이터**는
`data/seed/content.json` 번들로 레포에 들어 있고, 아래 한 줄이면 그대로 채워진다.

```bash
docker compose up -d postgres
uv run alembic upgrade head
uv run python -m scripts.seed load      # data/seed/content.json → DB
```

| 명령 | 하는 일 |
|---|---|
| `uv run python -m scripts.seed load` | 번들을 DB에 넣는다. **멱등** — 이미 있는 id는 건너뛰므로 몇 번 돌려도 안전하다. |
| `uv run python -m scripts.seed load --dry-run` | 쓰지 않고 삽입/건너뜀 건수만 보여 준다. |
| `uv run python -m scripts.seed load --replace` | 시드 테이블을 비우고 다시 채운다. 그 캐릭터를 참조하던 회원·대화 행도 함께 지워진다. |
| `uv run python -m scripts.seed info` | 번들과 현재 DB의 테이블별 행 수를 나란히 보여 준다. |
| `uv run python -m scripts.seed export` | 지금 DB의 콘텐츠를 번들로 다시 뽑는다(콘텐츠를 추가한 뒤 커밋용). |

원본과 **같은 id**로 들어가고, 넣은 뒤 시퀀스를 `max(id)` 뒤로 밀어 준다. 그래서 시드
적재 후에 새로 만든 행이 기존 id와 부딪히지 않는다.

**담기는 것**: `voice` · `character` · `character_chapter` · `character_stage` · `media` · `file_store` · `tag` ·
`character_media` · `character_photo` · `character_action` · `character_clip` ·
`character_clip_slot` · `character_clip_trigger` · `character_video` · `gallery` ·
`gallery_media` · `shorts` · `credit_package`.

**일부러 빠지는 것**: 회원·인증 세션·기기 토큰·대화 내역·좋아요·팔로우·크레딧 원장·이벤트
로그. 사람마다 다르고 개인정보라서 번들에 넣지 않는다.

> 시드는 **DB 행만** 복원한다. `file_store.key`가 가리키는 실제 이미지·영상 파일은 S3에
> 그대로 있어야 하므로, 팀원도 같은 `AWS_S3_BUCKET`·`CDN_BASE_URL`을 `.env`에 넣어야
> 미디어가 보인다. 버킷이 다르면 행은 들어가되 URL이 404가 된다.

콘텐츠를 새로 만들었다면 `export`로 번들을 갱신해 커밋한다:

```bash
uv run python -m scripts.seed export
git add data/seed/content.json && git commit -m "seed: 콘텐츠 갱신"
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

일반 테스트는 aiosqlite 인메모리 DB를 사용하고, 마이그레이션·시드 검증은
`MIGRATION_TEST_DATABASE_URL`이 가리키는 PostgreSQL에서 임시 DB를 만들어 실행한다.

## 구조

- `app/api` — 얇은 라우트(auth·characters·members·follows·shorts·gallery·conversations·credits·admin·health)와 응답 스키마
- `app/services` — 도메인 로직(auth·member·character·shorts·gallery·conversation·credit·storage)
- `app/models` — SQLAlchemy 모델(member·character·chatting·credit·gallery·media·shorts·video)
- `alembic/` — DB 마이그레이션
- `data/seed/` — 콘텐츠 시드 번들(`scripts/seed.py`로 export/load)
- `llmwiki/` — 아키텍처 결정(ADR)·도메인 규칙. 작업 전 `llmwiki/index.md` 라우팅 참고
- `docs/` — 시각 참조 문서(ERD·API 명세)
