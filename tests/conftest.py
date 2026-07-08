import pytest
import pytest_asyncio
from sqlalchemy import BigInteger
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

import app.models  # noqa: F401 — registers all models with Base
from app.db.base import Base
from app.db.session import get_db
from app.main import app

TEST_DB_URL = "sqlite+aiosqlite:///:memory:"


# SQLite는 선언 타입이 정확히 "INTEGER"인 PK만 rowid alias로 자동증가시킨다.
# 이 코드베이스는 모든 PK를 BigInteger로 선언하므로, id 없이 INSERT하는 서비스 코드
# (upsert·follow·like 등)가 테스트 하니스에서 실패한다. sqlite 방언에 한해
# BigInteger를 INTEGER로 렌더링해 자동증가를 살린다. 운영 DB(Postgres)는 영향 없음.
@compiles(BigInteger, "sqlite")
def _sqlite_bigint_as_integer(element, compiler, **kw):  # noqa: ANN001, ANN202
    return "INTEGER"


@pytest_asyncio.fixture
async def db():
    engine = create_async_engine(TEST_DB_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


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
