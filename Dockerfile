FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libpq5 tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.9.18 /uv /uvx /bin/

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev

COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app
# 시드 적재를 컨테이너 안에서도 돌릴 수 있게 스크립트와 번들을 함께 넣는다
# (docker compose exec api python -m scripts.seed load).
COPY scripts ./scripts
COPY data/seed ./data/seed
# 시드 묶음 뒤에 추가한 캐릭터 — characters 잡이 없으면 등록한다(scripts/load_characters.py).
COPY data/characters ./data/characters
# 웹툰 인트로의 신규 사진 — 배포 잡(stage-intro-panels)이 S3 에 올린다(내용 해시 키, 멱등).
COPY data/stage_intro_uploads ./data/stage_intro_uploads
# 만남 전 이야기·프로필 카드 묶음 — stage-intro-panels 잡이 읽는다. 없으면 잡이 실패한다.
COPY data/approved_stage_stories.json data/character_profile_cards.json ./data/
# 쇼츠·게시물 신규 원본/썸네일 — content-media 잡이 DB 행보다 먼저 S3에 멱등 업로드한다.
COPY data/content_media_uploads ./data/content_media_uploads
# 새 대표 사진 — profile-photos 잡이 S3 에 올리고 가리킨다(내용 해시 키, 멱등).
COPY data/profile_photo_uploads ./data/profile_photo_uploads
# 캐릭터 탐색·단계 영상 — character-media 잡이 S3 에 올리고 자리에 연결한다.
COPY data/character_media_uploads ./data/character_media_uploads
# 통화 영상 세트 — call-clips 잡이 S3 에 올리고 DB 에 등록한다(scripts/load_call_clips.py).
COPY data/call_clips.json ./data/call_clips.json
COPY data/call_clip_uploads ./data/call_clip_uploads
EXPOSE 8000 8001

# alembic은 여기서 돌지 않는다 — 컨테이너가 뜰 때마다 DDL이 돌면 replica가 둘 이상일 때
# 동시에 시도하고, 롤링 배포 중에는 구버전 컨테이너가 새 스키마를 보게 된다.
# 마이그레이션은 배포 직전 일회성 작업(ECS RunTask)으로 분리했다. 그래서 ENTRYPOINT를 두지
# 않는다 — CD가 같은 이미지로 command를 통째로 덮어써야 하기 때문이다.
CMD ["python", "-m", "app.server", "--host", "0.0.0.0", "--port", "8000"]
