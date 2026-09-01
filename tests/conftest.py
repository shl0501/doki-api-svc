"""테스트 하니스.

`.env` 를 먼저 무력화한 뒤에 앱을 들여온다. 개발자마다 다른 로컬 설정이 스위트의 통과
여부를 가르면 안 된다 — `ALLOWED_HOSTS` 가 좁게 잡힌 기계에서만 스트림·챕터 테스트가
전부 400 으로 떨어졌다.

호스트 검사는 **끈다**. 목록을 비우면 `create_app` 이 TrustedHostMiddleware 를 아예 세우지
않는다. 테스트마다 쓰는 호스트가 제각각이고(testserver·platform.test·chat-svc.test) 어떤
테스트는 host 헤더 없이 raw ASGI scope 를 직접 만든다 — 목록을 채우는 쪽으로 맞추면 그
전부를 쫓아다녀야 한다. 호스트 거부 자체를 검증하는 테스트는 없으므로 잃는 것도 없다.
"""

import os

# 앱을 들여오기 **전에** 정한다. `app.main` 이 import 되는 순간 미들웨어가 선다.
os.environ["ALLOWED_HOSTS"] = ""

import pytest
import pytest_asyncio
from sqlalchemy import BigInteger
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

import app.models  # noqa: F401 — registers all models with Base
from app.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app

TEST_DB_URL = "sqlite+aiosqlite:///:memory:"


@pytest.fixture(autouse=True)
def external_llm_off(monkeypatch):
    """테스트에서 외부 API 를 부르는 부가 기능을 전부 끈다.

    .env 에 OPENAI_API_KEY 와 AWS 키가 있으면 채팅 턴 테스트가 실제로 OpenAI 를 호출한다
    (실제로 그래서 스위트가 6초에서 80초로 늘고 요금이 나갔다). 이 기능들을 검증하는
    테스트는 이 픽스처를 끄고 직접 켠다.
    """
    settings = get_settings()
    monkeypatch.setattr(settings, "tts_enabled", False, raising=False)
    monkeypatch.setattr(settings, "clip_pick_enabled", False, raising=False)
    # 목록 숨김도 끈다. 테스트는 id 1부터 캐릭터를 만드는데, 운영 기본값(1 숨김)이
    # 그대로 적용되면 목록·탐색 테스트가 환경 설정에 따라 깨진다.
    monkeypatch.setattr(settings, "hidden_character_ids", "", raising=False)


@pytest.fixture
def admin_pw(monkeypatch):
    """관리자 비밀번호를 결정적으로 세팅(실제 .env 의존 제거)."""
    monkeypatch.setattr(get_settings(), "admin_password", "testpw", raising=False)
    return "testpw"


@pytest.fixture
def s3_on(monkeypatch):
    """S3를 켜진 것으로 보고 스토리지 함수들을 인메모리 가짜로 대체."""
    store = {}  # asset_id -> asset dict

    monkeypatch.setattr("app.services.storage.s3_enabled", lambda: True)
    monkeypatch.setattr(get_settings(), "aws_s3_prefix", "", raising=False)

    def _upload(*, character_id, category, content, filename, content_type=None, asset_id=None):
        asset_id = asset_id or f"asset{len(store)}"
        key = f"characters/{character_id}/{category}/{asset_id}/original"
        store[asset_id] = {
            "character_id": character_id, "category": category, "asset_id": asset_id,
            "url": f"https://cdn.test/{key}",
            "variants": [{"variant": "original", "url": f"https://cdn.test/{key}", "size": len(content)}],
            "last_modified": "2026-07-15T00:00:00",
        }
        return {"character_id": character_id, "category": category, "asset_id": asset_id,
                "key": key, "url": store[asset_id]["url"]}

    def _list(character_id, category=None):
        return [a for a in store.values()
                if a["character_id"] == character_id and (category is None or a["category"] == category)]

    def _delete(character_id, category, asset_id):
        return 1 if store.pop(asset_id, None) else 0

    monkeypatch.setattr("app.services.storage.upload", _upload)
    monkeypatch.setattr("app.services.storage.list_assets", _list)
    monkeypatch.setattr("app.services.storage.delete_asset", _delete)
    return store


# SQLite는 선언 타입이 정확히 "INTEGER"인 PK만 rowid alias로 자동증가시킨다.
# 이 코드베이스는 모든 PK를 BigInteger로 선언하므로, id 없이 INSERT하는 서비스 코드
# (upsert·follow·like 등)가 테스트 하니스에서 실패한다. sqlite 방언에 한해
# BigInteger를 INTEGER로 렌더링해 자동증가를 살린다. 운영 DB(Postgres)는 영향 없음.
@compiles(BigInteger, "sqlite")
def _sqlite_bigint_as_integer(element, compiler, **kw):  # noqa: ANN001, ANN202
    return "INTEGER"


@pytest_asyncio.fixture
async def db_session_factory():
    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield factory
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture
async def db(db_session_factory):
    factory = db_session_factory
    async with factory() as session:
        yield session


@pytest_asyncio.fixture
async def client(db):
    from httpx import ASGITransport, AsyncClient

    async def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://localhost"
    ) as c:
        yield c
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def request_scoped_client(db_session_factory):
    from httpx import ASGITransport, AsyncClient

    async def _override_db():
        async with db_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://localhost"
    ) as c:
        yield c
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def add_call_stage_catalog(db, monkeypatch):
    from app.models.character.character_clip import CharacterClip
    from app.models.character.character_stage import CharacterStage
    from app.models.media.media import Media

    monkeypatch.setattr(
        "app.services.character.character_get.MIN_CLIPS_PER_STAGE", 1
    )

    async def add(
        character_id: int,
        stages: tuple[tuple[int, str, str], ...] = (
            (1, "relationship", "알아가는 중"),
            (2, "relationship", "썸타는 중"),
            (3, "relationship", "여자친구"),
            (4, "bonus", "특전"),
        ),
    ) -> None:
        for stage_no, kind, label in stages:
            db.add(
                CharacterStage(
                    character_id=character_id,
                    stage_no=stage_no,
                    kind=kind,
                    label=label,
                )
            )
            media = Media(media_type="video", status="ready")
            db.add(media)
            await db.flush()
            db.add(
                CharacterClip(
                    character_id=character_id,
                    media_id=media.id,
                    clip_key=f"stage-{stage_no}-idle",
                    stage=stage_no,
                    status="live",
                )
            )
        await db.flush()

    return add
