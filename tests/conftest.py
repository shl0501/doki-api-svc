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
# 설정 기본값은 운영(DEBUG=false)이다. 스위트는 개발 모드에서 돈다 — 개발 회원 폴백과
# 개발 라우트를 쓰는 테스트가 있고, 운영 검증은 tests/test_config.py 가 따로 본다.
os.environ["DEBUG"] = "true"

import pytest
import pytest_asyncio
from sqlalchemy import BigInteger, event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

import app.models  # noqa: F401 — registers all models with Base
from app.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from tests.app_settings_seed import seed_app_settings, set_app_setting

TEST_DB_URL = "sqlite+aiosqlite:///:memory:"


@pytest.fixture(autouse=True)
def reset_dispatch_rotation():
    """dispatch 종류 rotation 은 프로세스 상태다. 시험이 앞 시험의 차례를 물려받으면 안 된다.

    `run_one_due` 를 부르는 시험이 여러 파일에 흩어져 있어서, 초기화를 각 파일이 따로
    선언하면 빠진 파일이 실행 순서에 의존하게 된다. 그래서 공용 conftest 에 둔다.
    """
    from app.services.conversation.finalization_worker import dispatch_rotation

    dispatch_rotation.reset()
    yield
    dispatch_rotation.reset()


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
    # 미디어 주소 서명도 끈다. 개발자 .env 에 서명 키가 있으면 URL 을 단언하는 테스트가
    # 그 기계에서만 깨진다. 서명 자체는 tests/services/test_media_signing.py 가 따로 본다.
    monkeypatch.setattr(settings, "media_signing_key_id", "", raising=False)



@pytest.fixture
def delegate_chat(monkeypatch):
    """채팅 위임 스텁을 깐다.

    ADR-0017 이후 로컬 생성 폴백이 없다 — `chat_enabled` 캐릭터의 턴은 전부 chat-svc 를
    탄다. 그래서 대사 내용이 관심사가 아닌 테스트(방 생성·이력·사진 첨부)도 위임을
    지나가야 한다. 반환된 함수에 이 턴이 돌려줄 세그먼트를 넘긴다.

    위임 자체를 검증하는 테스트는 이 픽스처를 쓰지 않고 직접 monkeypatch 한다.
    """

    def _install(segments: list[str], *, run_id: str = "run-test") -> None:
        from tests.finalization_helpers import stub_run_identity
        stub_run_identity(monkeypatch)
        async def ensure_run(*args, **kwargs):
            return run_id

        async def send_turn(*args, **kwargs):
            return list(segments)

        monkeypatch.setattr(
            "app.services.character_chat.service.chat_svc.ensure_run", ensure_run
        )
        monkeypatch.setattr(
            "app.services.character_chat.service.chat_svc.send_turn", send_turn
        )

    return _install


# SQLite는 선언 타입이 정확히 "INTEGER"인 PK만 rowid alias로 자동증가시킨다.
# 이 코드베이스는 모든 PK를 BigInteger로 선언하므로, id 없이 INSERT하는 서비스 코드
# (upsert·follow·like 등)가 테스트 하니스에서 실패한다. sqlite 방언에 한해
# BigInteger를 INTEGER로 렌더링해 자동증가를 살린다. 운영 DB(Postgres)는 영향 없음.
@compiles(BigInteger, "sqlite")
def _sqlite_bigint_as_integer(element, compiler, **kw):  # noqa: ANN001, ANN202
    return "INTEGER"


@pytest.fixture(autouse=True)
def reset_app_settings_cache():
    """운영 설정은 프로세스 메모리에 잠깐 담긴다. 앞 시험의 DB 값을 물려받으면 안 된다."""
    from app.services import app_settings

    app_settings.invalidate()
    yield
    app_settings.invalidate()


# 표 이름 집합 → create_all 이 실제로 낸 DDL 스크립트.
# create_all 은 표마다 존재 확인을 하고 DDL 220개를 aiosqlite 스레드로 하나씩 넘겨 시험 하나에
# 0.25초가 든다. 같은 DDL 을 executescript 로 한 번에 넘기면 0.02초다. 모델이 늦게 등록돼
# 표 집합이 달라지면 다시 기록하므로 시험이 받는 스키마는 create_all 과 같다.
_SCHEMA_SCRIPTS: dict[frozenset[str], str] = {}


async def _create_schema(engine) -> None:
    tables = frozenset(Base.metadata.tables)
    script = _SCHEMA_SCRIPTS.get(tables)
    if script is not None:
        async with engine.connect() as conn:
            raw = await conn.get_raw_connection()
            await raw.driver_connection.executescript(script)
        return

    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001, ANN202
        assert not parameters, f"DDL 에 바인드 값이 있어 스크립트로 재생할 수 없다: {statement}"
        statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        async with engine.begin() as conn:
            # 새 DB 라 존재 확인이 필요 없다.
            await conn.run_sync(Base.metadata.create_all, checkfirst=False)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    _SCHEMA_SCRIPTS[tables] = "".join(f"{statement};\n" for statement in statements)


@pytest_asyncio.fixture
async def db_session_factory(request, tmp_path):
    # Real background runners need independent transactions; SQLite StaticPool
    # reuses one connection and a worker rollback can erase request setup.
    url = (f"sqlite+aiosqlite:///{tmp_path / 'finalization.db'}"
           if "finalization_runtime" in request.fixturenames or request.node.get_closest_marker("independent_transactions") else TEST_DB_URL)
    engine = create_async_engine(url)
    await _create_schema(engine)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    # 운영에서는 마이그레이션이 설정 행을 넣는다. 스위트는 create_all 로 표를 세우므로
    # 여기서 넣는다 — 행이 없으면 설정을 읽는 코드가 전부 실패한다(의도한 동작).
    async with factory() as session:
        await seed_app_settings(session)
        await session.commit()
    yield factory
    # 메모리 DB 는 엔진과 함께, 파일 DB 는 tmp_path 와 함께 사라지므로 drop_all 은 하지 않는다.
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
    from app.services.character.stage_lookup import require_stage_id
    from app.models.media.media import Media

    await set_app_setting(db, "stage.min_clips", "1")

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
            from sqlalchemy import select
            row = await db.scalar(select(CharacterStage).where(CharacterStage.character_id == character_id, CharacterStage.stage_no == stage_no))
            if row is None:
                row = CharacterStage(character_id=character_id, stage_no=stage_no, mode="FREE_CHAT" if kind == "bonus" else "MISSION", entry_relationship_stage="STRANGER", turn_limit=None if kind == "bonus" else 10)
                db.add(row)
            row.display_name = label
            media = Media(media_type="video", status="ready")
            db.add(media)
            await db.flush()
            db.add(
                CharacterClip(
                    character_stage_id=await require_stage_id(db, character_id, stage_no),
                    media_id=media.id,
                    clip_key=f"stage-{stage_no}-idle",
                    status="live",
                )
            )
        await db.flush()

    return add


@pytest.fixture(autouse=True)
def isolate_background_finalization(monkeypatch):
    """Unrelated TestClient lifespans must not poll the application's configured DB.

    Worker behavior uses real workers with dedicated test factories. Resource-order
    tests replace this double with their recording lifecycle implementation.
    """
    class DisabledWorker:
        def __init__(self, *args, **kwargs):
            pass
        def start(self):
            pass
        async def stop(self):
            pass
    monkeypatch.setattr('app.main.FinalizationWorker', DisabledWorker)
    monkeypatch.setattr('app.main.PaymentWorker', DisabledWorker)
    monkeypatch.setattr('app.web_main.PaymentWorker', DisabledWorker)


@pytest_asyncio.fixture
async def finalization_runtime(db_session_factory, monkeypatch):
    """Explicit lifespan for endpoint tests that await durable completion."""
    from app.services.conversation.finalization_worker import FinalizationWorker
    from tests.finalization_helpers import stub_registered_run_reads
    stub_registered_run_reads(monkeypatch, db_session_factory)

    monkeypatch.setattr(get_settings(), "call_finalization_concurrency", 1)
    runner = FinalizationWorker(db_session_factory, poll_seconds=0.01)
    runner.start()
    try:
        yield runner
    finally:
        await runner.stop()
