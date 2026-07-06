# dokilabs-backend

dokilabs iOS 앱의 FastAPI 백엔드. uv로 관리한다.

## 개발 환경

```bash
uv sync                 # 의존성 설치 (.venv)
cp .env.example .env    # 환경변수 설정
docker compose up -d db # 로컬 PostgreSQL
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

## 테스트

```bash
uv run pytest
```

테스트는 aiosqlite 인메모리 DB를 사용하므로 PostgreSQL 없이 실행된다.

## 구조

- `app/api` — 라우트(auth·characters·posts·health)와 스키마
- `app/models` — SQLAlchemy 모델 (member, character, chatting, credit, gallery, media, post, video)
- `app/services` — 도메인 로직 (auth: Apple/Google ID 토큰 검증·JWT 발급)
- `alembic/` — DB 마이그레이션
- `docs/api-spec.html` — frontend2 분석 기반 API 명세서
