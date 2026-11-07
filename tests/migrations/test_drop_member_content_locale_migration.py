"""Stage C contract: disposable PostgreSQL only; never application DATABASE_URL.

Runs from the staged sibling tree or after copying into tests/migrations. The
always-on tests exercise emitted migration operations at the database boundary;
the PostgreSQL tests remain a mandatory release gate, including Stage B runtime.
"""
from __future__ import annotations

import importlib.util
import io
import os
from pathlib import Path
import sqlite3
import sys
from uuid import UUID, uuid4

import psycopg
import pytest
import pytest_asyncio
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.runtime.environment import EnvironmentContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, create_mock_engine, inspect, select, text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.pool import NullPool
from tests.chat_clients import current_chat, install_chat, same_chat, stub_clients

ARTIFACT_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = (
    ARTIFACT_ROOT.parent / "api-svc"
    if ARTIFACT_ROOT.name == "stage-c-artifacts"
    else ARTIFACT_ROOT
)
sys.path.insert(0, str(REPO_ROOT))
MIGRATION_PATH = ARTIFACT_ROOT / "alembic/versions/138_drop_member_content_locale.py"
BASE_REVISION = "137_media_app_hidden"
DROP_REVISION = "138_drop_member_content_locale"


def _migration():
    assert MIGRATION_PATH.is_file(), "Stage C drop migration has not been implemented"
    spec = importlib.util.spec_from_file_location("stage_c_drop_member_locale", MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _captured_upgrade(monkeypatch, *, unsafe=False):
    """Substitute only the unavailable PG boundary; keep Alembic DDL real."""
    statements = []

    class Result:
        def scalar(self):
            return unsafe

    class Probe:
        dialect = None

        def exec_driver_sql(self, sql):
            statements.append(" ".join(sql.split()))
            return Result()

    def emit(sql, *args, **kwargs):
        statements.append(" ".join(str(sql.compile(dialect=engine.dialect)).split()))

    engine = create_mock_engine("postgresql+psycopg://", emit)
    Probe.dialect = engine.dialect
    context = MigrationContext.configure(connection=engine.connect())
    module = _migration()
    with Operations.context(context):
        monkeypatch.setattr(module.op, "get_bind", lambda: Probe())
        if unsafe:
            with pytest.raises(RuntimeError, match="(?i)(unconverted|reconcil|migrat)"):
                module.upgrade()
        else:
            module.upgrade()
    return statements


def _downgrade_sql():
    output = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output},
    )
    with Operations.context(context):
        _migration().downgrade()
    return output.getvalue()


def test_upgrade_rejects_unconverted_nondefault_null_before_destructive_ddl(monkeypatch):
    statements = _captured_upgrade(monkeypatch, unsafe=True)
    assert any("preferred_locale IS NULL" in sql and "content_locale <> 'ko'" in sql for sql in statements)
    assert not any("DROP " in sql.upper() for sql in statements)


def test_upgrade_bounds_lock_and_statement_time_before_validation(monkeypatch):
    statements = _captured_upgrade(monkeypatch)
    assert statements[:2] == [
        "SET LOCAL lock_timeout = '5s'", "SET LOCAL statement_timeout = '30s'",
    ]
    lock = next(i for i, sql in enumerate(statements) if sql == "LOCK TABLE member IN ACCESS EXCLUSIVE MODE")
    guard = next(i for i, sql in enumerate(statements) if "SELECT EXISTS" in sql)
    first_drop = next(i for i, sql in enumerate(statements) if "DROP " in sql)
    assert lock < guard < first_drop


def test_upgrade_drops_only_member_content_column_and_its_check(monkeypatch):
    statements = _captured_upgrade(monkeypatch)
    mutations = [sql for sql in statements if sql.startswith(("ALTER ", "UPDATE ", "DELETE ", "DROP "))]
    assert mutations == [
        "ALTER TABLE member DROP CONSTRAINT ck_member_content_locale",
        "ALTER TABLE member DROP COLUMN content_locale",
    ]


def test_downgrade_projection_preserves_preferred_and_unrelated_data():
    sql = _downgrade_sql()
    statements = [" ".join(part.split()) for part in sql.split(";") if part.strip()]
    projection = [part for part in statements if part.startswith("UPDATE ")]
    assert len(projection) == 1
    # Execute the actual emitted CASE against independent literal fixtures.
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE member (id INTEGER PRIMARY KEY, preferred_locale TEXT, content_locale TEXT, nickname TEXT)")
        rows = [(1, None, "keep-1"), (2, "ko-KR", "keep-2"), (3, "en-US", "keep-3"), (4, "ja-JP", "keep-4"), (5, "hi-IN", "keep-5")]
        db.executemany("INSERT INTO member (id, preferred_locale, nickname) VALUES (?, ?, ?)", rows)
        db.execute(projection[0])
        assert db.execute("SELECT id, preferred_locale, nickname FROM member ORDER BY id").fetchall() == rows
        assert db.execute("SELECT content_locale FROM member ORDER BY id").fetchall() == [("ko",), ("ko",), ("en",), ("ja",), ("hi",)]
    finally:
        db.close()
    assert statements[:2] == ["SET LOCAL lock_timeout = '5s'", "SET LOCAL statement_timeout = '30s'"]
    assert statements[2] == "ALTER TABLE member ADD COLUMN content_locale VARCHAR(16)"
    assert any("ALTER COLUMN content_locale SET DEFAULT 'ko'" in part for part in statements)
    assert any("ALTER COLUMN content_locale SET NOT NULL" in part for part in statements)
    assert any("ADD CONSTRAINT ck_member_content_locale CHECK" in part and "'hi'" in part for part in statements)


@pytest.fixture
def pg_schema(monkeypatch):
    url = os.environ.get("MIGRATION_TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("MIGRATION_TEST_DATABASE_URL is required; Stage C PostgreSQL gate has NOT passed")
    monkeypatch.setenv("DEBUG", "true")
    monkeypatch.setenv("ALLOWED_HOSTS", "")
    from app.config import Settings, get_settings
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    get_settings.cache_clear()
    # psycopg accepts both the migration-suite URI and keyword conninfo format.
    info = psycopg.conninfo.conninfo_to_dict(url)
    schema = "locale_drop_" + uuid4().hex
    sync_url = URL.create(
        "postgresql+psycopg", username=info.get("user"), password=info.get("password"),
        host=info.get("host", "localhost"), port=int(info.get("port", 5432)),
        database=info.get("dbname"),
    )
    engine = create_engine(
        sync_url, connect_args={"options": f"-csearch_path={schema}"}, poolclass=NullPool,
    )
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
            assert connection.scalar(text("SELECT current_schema()")) == schema
        yield engine, schema
    finally:
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        finally:
            engine.dispose()
            get_settings.cache_clear()


def _apply(connection, direction):
    context = MigrationContext.configure(connection)
    with Operations.context(context):
        getattr(_migration(), direction)()


def _legacy_schema(engine):
    # Focused legacy fixture proves only member data/check/column are changed.
    with engine.begin() as connection:
        connection.exec_driver_sql("""
            CREATE TABLE member (
                id BIGSERIAL PRIMARY KEY,
                nickname VARCHAR(255), status VARCHAR(50), preferred_locale VARCHAR(10),
                content_locale VARCHAR(16) DEFAULT 'ko' NOT NULL,
                CONSTRAINT ck_member_content_locale CHECK (content_locale IN ('ko','en','ja','hi')),
                CONSTRAINT ck_member_preferred_locale CHECK (preferred_locale IS NULL OR preferred_locale IN ('ko-KR','en-US','ja-JP','hi-IN')),
                CONSTRAINT ck_member_test_nickname CHECK (nickname IS NULL OR nickname <> '')
            )
        """)
        connection.exec_driver_sql("""
            CREATE TABLE session_fixture (
                id BIGSERIAL PRIMARY KEY, member_id BIGINT REFERENCES member(id),
                locale VARCHAR(16) NOT NULL, voice_id UUID NOT NULL,
                request JSONB NOT NULL, idempotency_key TEXT NOT NULL
            )
        """)
        connection.exec_driver_sql("""
            CREATE TABLE content_fixture (
                id BIGSERIAL PRIMARY KEY, locale VARCHAR(16) NOT NULL,
                CONSTRAINT ck_content_fixture_locale CHECK (locale IN ('ko','en','ja','hi'))
            )
        """)


def _rows(connection, statement):
    return list(connection.execute(text(statement)).mappings())


def test_postgres_upgrade_preserves_accounts_sessions_and_other_locale_tables(pg_schema):
    engine, schema = pg_schema
    _legacy_schema(engine)
    with engine.begin() as connection:
        original_timeouts = (
            connection.exec_driver_sql("SHOW lock_timeout").scalar(),
            connection.exec_driver_sql("SHOW statement_timeout").scalar(),
        )
        connection.exec_driver_sql("""
            INSERT INTO member (nickname, status, preferred_locale, content_locale) VALUES
            ('unset','guest',NULL,'ko'), ('korean','active','ko-KR','ko'),
            ('english','active','en-US','ja'), ('japanese','active','ja-JP','en'),
            ('hindi','active','hi-IN','ko')
        """)
        connection.exec_driver_sql("""
            INSERT INTO session_fixture (member_id,locale,voice_id,request,idempotency_key)
            VALUES (5,'ko','11111111-1111-4111-8111-111111111111','{"locale":"ko","voiceId":"pinned"}','same-key')
        """)
        connection.exec_driver_sql("INSERT INTO content_fixture (locale) VALUES ('ko'),('en'),('ja'),('hi')")
        before_members = _rows(connection, "SELECT id,nickname,status,preferred_locale FROM member ORDER BY id")
        before_sessions = _rows(connection, "SELECT * FROM session_fixture ORDER BY id")
        before_content = _rows(connection, "SELECT * FROM content_fixture ORDER BY id")
        before_columns = {col["name"]: col for col in inspect(connection).get_columns("member", schema=schema)}
        before_checks = {c["name"]: c for c in inspect(connection).get_check_constraints("member", schema=schema)}
        _apply(connection, "upgrade")
        after_columns = {col["name"]: col for col in inspect(connection).get_columns("member", schema=schema)}
        assert set(after_columns) == set(before_columns) - {"content_locale"}
        for name, after in after_columns.items():
            before = before_columns[name]
            assert {**after, "type": str(after["type"])} == {**before, "type": str(before["type"])}
        after_checks = {c["name"]: c for c in inspect(connection).get_check_constraints("member", schema=schema)}
        assert after_checks == {key: value for key, value in before_checks.items() if key != "ck_member_content_locale"}
        assert _rows(connection, "SELECT id,nickname,status,preferred_locale FROM member ORDER BY id") == before_members
        assert _rows(connection, "SELECT * FROM session_fixture ORDER BY id") == before_sessions
        assert _rows(connection, "SELECT * FROM content_fixture ORDER BY id") == before_content
        assert connection.exec_driver_sql("SHOW lock_timeout").scalar() == "5s"
        assert connection.exec_driver_sql("SHOW statement_timeout").scalar() == "30s"
    # SET LOCAL must not change another connection's settings.
    with engine.connect() as connection:
        assert (
            connection.exec_driver_sql("SHOW lock_timeout").scalar(),
            connection.exec_driver_sql("SHOW statement_timeout").scalar(),
        ) == original_timeouts


@pytest.mark.parametrize("legacy", ["en", "ja", "hi"])
def test_postgres_rejects_unconverted_null_without_schema_or_data_changes(pg_schema, legacy):
    engine, schema = pg_schema
    _legacy_schema(engine)
    with engine.begin() as connection:
        connection.execute(text("INSERT INTO member (nickname,preferred_locale,content_locale) VALUES ('unconverted',NULL,:locale)"), {"locale": legacy})
    with engine.connect() as connection:
        before = _rows(connection, "SELECT * FROM member")
    with pytest.raises(RuntimeError, match="(?i)(unconverted|reconcil|migrat)"):
        with engine.begin() as connection:
            _apply(connection, "upgrade")
    with engine.connect() as connection:
        assert _rows(connection, "SELECT * FROM member") == before
        assert "content_locale" in {col["name"] for col in inspect(connection).get_columns("member", schema=schema)}
        assert "ck_member_content_locale" in {check["name"] for check in inspect(connection).get_check_constraints("member", schema=schema)}


def test_postgres_downgrade_projects_current_choice_and_restores_constraints(pg_schema):
    engine, schema = pg_schema
    _legacy_schema(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("""
            INSERT INTO member (nickname,preferred_locale,content_locale) VALUES
            ('unset',NULL,'ko'),('ko','ko-KR','ko'),('en','en-US','ja'),
            ('ja','ja-JP','en'),('hi','hi-IN','ko')
        """)
        connection.exec_driver_sql("""
            INSERT INTO session_fixture (member_id,locale,voice_id,request,idempotency_key)
            VALUES (5,'ko','11111111-1111-4111-8111-111111111111','{"locale":"ko"}','pinned-key')
        """)
        connection.exec_driver_sql("INSERT INTO content_fixture (locale) VALUES ('hi')")
        before_sessions = _rows(connection, "SELECT * FROM session_fixture ORDER BY id")
        before_content = _rows(connection, "SELECT * FROM content_fixture ORDER BY id")
        _apply(connection, "upgrade")
        # Downgrade must use the selection made after the drop, not a legacy backup.
        connection.exec_driver_sql("UPDATE member SET preferred_locale='hi-IN' WHERE nickname='en'")
        before = _rows(connection, "SELECT id,nickname,status,preferred_locale FROM member ORDER BY id")
        _apply(connection, "downgrade")
        assert _rows(connection, "SELECT * FROM session_fixture ORDER BY id") == before_sessions
        assert _rows(connection, "SELECT * FROM content_fixture ORDER BY id") == before_content
        assert _rows(connection, "SELECT id,nickname,status,preferred_locale FROM member ORDER BY id") == before
        assert [row["content_locale"] for row in _rows(connection, "SELECT content_locale FROM member ORDER BY id")] == ["ko","ko","hi","ja","hi"]
        column = next(col for col in inspect(connection).get_columns("member", schema=schema) if col["name"] == "content_locale")
        assert column["nullable"] is False and "'ko'" in column["default"]
        assert "ck_member_preferred_locale" in {check["name"] for check in inspect(connection).get_check_constraints("member", schema=schema)}
        assert connection.exec_driver_sql("INSERT INTO member DEFAULT VALUES RETURNING preferred_locale,content_locale").one() == (None,"ko")
        for locale, preferred in (("ko","ko-KR"),("en","en-US"),("ja","ja-JP"),("hi","hi-IN")):
            connection.execute(
                text("INSERT INTO member (content_locale,preferred_locale) VALUES (:locale,:preferred)"),
                {"locale": locale, "preferred": preferred},
            )
        for statement, error in [
            ("INSERT INTO member (content_locale) VALUES ('fr')", psycopg.errors.CheckViolation),
            ("INSERT INTO member (content_locale) VALUES (NULL)", psycopg.errors.NotNullViolation),
            ("INSERT INTO member (preferred_locale) VALUES ('fr-FR')", psycopg.errors.CheckViolation),
        ]:
            savepoint = connection.begin_nested()
            try:
                try:
                    connection.exec_driver_sql(statement)
                except IntegrityError as exc:
                    assert isinstance(exc.orig, error)
                else:
                    pytest.fail(f"constraint was not enforced: {statement}")
            finally:
                savepoint.rollback()
        _apply(connection, "upgrade")
        assert "content_locale" not in {col["name"] for col in inspect(connection).get_columns("member", schema=schema)}


def _migrate(connection, revision, *, downgrade=False):
    """Run the real existing Alembic chain on the supplied schema connection.

    Avoid env.py because it deliberately replaces sqlalchemy.url with app settings.
    This is Alembic command.upgrade's revision walker with an explicit connection.
    """
    assert (REPO_ROOT / "alembic/versions/137_media_app_hidden.py").is_file(), (
        "Integrate upstream 52d3771 / 137_media_app_hidden before the Stage C full-chain gate"
    )
    config = Config()
    config.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    # Combine both read-only revision directories. No revision is copied into the
    # active tree, and after handoff both paths naturally collapse to one.
    version_locations = list(dict.fromkeys([
        str(REPO_ROOT / "alembic/versions"),
        str(ARTIFACT_ROOT / "alembic/versions"),
    ]))
    script = ScriptDirectory(str(REPO_ROOT / "alembic"), version_locations=version_locations)
    walk = script._downgrade_revs if downgrade else script._upgrade_revs
    with EnvironmentContext(config, script, fn=lambda rev, ctx: walk(revision, rev)) as environment:
        environment.configure(connection=connection)
        with environment.begin_transaction():
            environment.run_migrations()


@pytest_asyncio.fixture
async def dropped_runtime(pg_schema, monkeypatch):
    engine, schema = pg_schema
    from app.config import get_settings
    with engine.connect() as connection:
        _migrate(connection, BASE_REVISION)
        assert connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar() == BASE_REVISION
        connection.commit()
    with engine.connect() as connection:
        _migrate(connection, DROP_REVISION)
        assert connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar() == DROP_REVISION
        connection.commit()
    with engine.connect() as connection:
        # 런타임은 지금 ORM 으로 돈다 — 뒤 마이그레이션이 더한 컬럼(140 video_chatting.aside_*)까지 올린다.
        _migrate(connection, "heads")
        connection.commit()
    settings = get_settings()
    for name, value in (
        ("clip_pick_enabled", False),
        ("media_signing_key_id", ""), ("allowed_hosts", ""),
    ):
        monkeypatch.setattr(settings, name, value)
    async_engine = create_async_engine(
        engine.url.set(drivername="postgresql+asyncpg"),
        connect_args={"server_settings": {"search_path": schema}},
        poolclass=NullPool,
    )
    factory = async_sessionmaker(async_engine, expire_on_commit=False)
    import app.db.session
    monkeypatch.setattr(app.db.session, "AsyncSessionLocal", factory)
    try:
        yield factory, engine, schema
    finally:
        await async_engine.dispose()
        get_settings.cache_clear()


@pytest_asyncio.fixture
async def dropped_client(dropped_runtime, monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from app.api.routes.auth import router as auth_router
    from app.api.routes.members import router as members_router
    from app.db.session import get_db
    factory, _, _ = dropped_runtime
    from app.services.observability.error_code import install_error_handlers
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(auth_router)
    app.include_router(members_router)

    async def override_db():
        async with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    app.state.clients = stub_clients(google_jwks=None)
    # Only identity-provider verification is external. All auth/ORM/token work is real.
    async def verified_token(token, _jwks):
        return {"sub": "stage-c-sub", "email": "stage-c@example.test", "name": "stage-c"}

    monkeypatch.setattr("app.api.routes.auth.verify_google_id_token", verified_token)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as client:
        yield client


@pytest.mark.asyncio
async def test_post_drop_orm_auth_member_get_both_preferences_and_profile(dropped_runtime, dropped_client):
    from app.models.member.member import Member
    factory, engine, schema = dropped_runtime
    assert "content_locale" not in Member.__table__.c, "Stage B Member mapping is required before Stage C"
    with engine.connect() as connection:
        assert "content_locale" not in {col["name"] for col in inspect(connection).get_columns("member", schema=schema)}
    client = dropped_client
    assert (await client.get("/api/v1/members/me")).status_code == 401
    login = await client.post("/api/v1/auth/google", json={"id_token": "fixture-token"})
    assert login.status_code == 200, login.text
    member_id = login.json()["member"]["id"]
    headers = {"Authorization": "Bearer " + login.json()["access_token"]}
    response = await client.get("/api/v1/members/me", headers=headers)
    assert response.status_code == 200, response.text
    assert (response.json()["preferred_locale"], response.json()["content_locale"]) == (None,"ko")
    for payload, expected in [
        ({"preferred_locale":"hi-IN"}, ("hi-IN","hi")),
        ({"content_locale":"ja"}, ("ja-JP","ja")),
    ]:
        response = await client.patch("/api/v1/members/me/preferences", headers=headers, json=payload)
        assert response.status_code == 200, response.text
        assert response.json() == payload
        response = await client.get("/api/v1/members/me", headers=headers)
        assert response.status_code == 200, response.text
        assert (response.json()["preferred_locale"], response.json()["content_locale"]) == expected
    profile = await client.patch("/api/v1/members/me", headers=headers, json={"nickname":"updated","birth_date":"2000-01-01","gender":"none"})
    assert profile.status_code == 200, profile.text
    assert (profile.json()["preferred_locale"],profile.json()["content_locale"]) == ("ja-JP","ja")
    relogin = await client.post("/api/v1/auth/google", json={"id_token":"fixture-token"})
    assert relogin.status_code == 200 and relogin.json()["member"]["id"] == member_id
    refresh = await client.post("/api/v1/auth/refresh", json={"refresh_token":relogin.json()["refresh_token"]})
    assert refresh.status_code == 200, refresh.text
    guest = await client.post("/api/v1/auth/guest", json={"device_id":"stage-c-device"})
    assert guest.status_code == 200, guest.text
    guest_headers = {"Authorization":"Bearer " + guest.json()["access_token"]}
    guest_me = await client.get("/api/v1/members/me", headers=guest_headers)
    assert (guest_me.json()["preferred_locale"],guest_me.json()["content_locale"]) == (None,"ko")
    patch = await client.patch("/api/v1/members/me/preferences", headers=guest_headers, json={"content_locale":"en"})
    assert patch.status_code == 200, patch.text
    async with factory() as db:
        # Full ORM selects must work even for operations unrelated to locale.
        member = await db.get(Member, member_id)
        guest_member = await db.get(Member, guest.json()["member"]["id"])
        assert member.preferred_locale == "ja-JP" and member.nickname == "updated"
        assert guest_member.preferred_locale == "en-US" and guest_member.status == "guest"


async def _new_call(factory, *, preferred="hi-IN"):
    from app.models import Character, CharacterStage, CharacterVoice, CharacterVoiceLanguage, Member, MemberCharacter, VideoChatting
    from app.services.conversation.finalization_worker import now
    async with factory() as db:
        member = Member(nickname="call-user", status="active", preferred_locale=preferred)
        bundle = CharacterVoice(name="stage-c-voices", languages=[
            CharacterVoiceLanguage(language="hi", voice_id=UUID("33333333-3333-4333-8333-333333333333")),
            CharacterVoiceLanguage(language="en", voice_id=UUID("22222222-2222-4222-8222-222222222222")),
        ])
        db.add_all([member, bundle])
        await db.flush()
        character = Character(name="stage-c", handle="stage-c-call", is_active=True, chat_enabled=True, voice_id=bundle.id)
        db.add(character)
        await db.flush()
        stage = CharacterStage(character_id=character.id, stage_no=1, mode="FREE_CHAT", entry_relationship_stage="STRANGER", turn_limit=None)
        pair = MemberCharacter(member_id=member.id, character_id=character.id)
        db.add_all([stage, pair])
        await db.flush()
        call = VideoChatting(member_id=member.id, character_id=character.id, member_character_id=pair.id, character_stage_id=stage.id, status="active", started_at=now(), mission_stage=1)
        db.add(call)
        await db.commit()
        return member.id, character.id, character.character_uid, stage.stage_uid, call.id, bundle.id


def _remote_sessions(monkeypatch, *, character_uid, stage_uid, lose_first_response=False):
    """Only the chat-svc network boundary is fake; local request/bind code is real."""
    from httpx import Response
    from app.services.character import chat_svc
    sent = []

    class Remote:
        configured = True
        session_path = staticmethod(chat_svc.ChatSvcRest.session_path)

        async def post(self, path, **kwargs):
            from copy import deepcopy
            sent.append((path, deepcopy(kwargs)))
            if lose_first_response and len(sent) == 1:
                return None  # Remote creation succeeded; its HTTP response was lost.
            return Response(201, json={"runId":"stage-c-run"})

        async def get(self, path, **kwargs):
            return Response(200, json={
                "runId":"stage-c-run", "characterUid":str(character_uid),
                "chapterUid":str(stage_uid), "chapter":{"status":"ACTIVE","turnLimit":None},
                "turn":{"used":0,"remaining":None},
            })

    install_chat(monkeypatch, same_chat(Remote()))
    return sent


@pytest.mark.asyncio
async def test_post_drop_new_call_pins_derived_locale_and_matching_voice(dropped_runtime, monkeypatch):
    from app.models import CallFinalizationIntent, Member
    from app.services.character import chat_svc
    factory, _, _ = dropped_runtime
    assert "content_locale" not in Member.__table__.c, "Stage B Member mapping is required before Stage C"
    mid, cid, cuid, suid, call_id, _ = await _new_call(factory)
    sent = _remote_sessions(monkeypatch, character_uid=cuid, stage_uid=suid)
    assert await chat_svc._content_locale_for(mid) == "hi"
    assert await chat_svc.ensure_run_for_call(current_chat(), mid, cid, cuid, call_id) == "stage-c-run"
    assert len(sent) == 1
    assert sent[0][1]["json"] == {
        "locale":"hi", "voiceId":"33333333-3333-4333-8333-333333333333", "userDisplayName":"call-user",
    }
    async with factory() as db:
        intent = await db.get(CallFinalizationIntent, call_id)
        assert intent.run_id == "stage-c-run"
        assert intent.session_request["body"] == sent[0][1]["json"]
        assert intent.session_idempotency_key == sent[0][1]["extra_headers"]["Idempotency-Key"]


@pytest.mark.asyncio
async def test_post_drop_worker_recovers_fixed_request_after_account_and_voice_change(dropped_runtime, monkeypatch):
    from app.config import get_settings
    from app.models import CallFinalizationIntent, CharacterVoiceLanguage, Member
    from app.services.character import chat_svc
    from app.services.conversation import finalization_worker as worker
    from app.services.member.preferences import update_account_locale
    factory, _, _ = dropped_runtime
    assert "content_locale" not in Member.__table__.c, "Stage B Member mapping is required before Stage C"
    mid, cid, cuid, suid, call_id, bundle_id = await _new_call(factory)
    sent = _remote_sessions(monkeypatch, character_uid=cuid, stage_uid=suid, lose_first_response=True)
    monkeypatch.setattr(get_settings(), "chat_svc_turn_timeout_seconds", 0.1)
    from app.services.character.run_open import RunOpenReason, RunOpenRejected
    # 세션 응답을 잃은 첫 시도는 아직 실행을 확인하지 못했다. 예전에는 None 이었고,
    # 이제는 같은 사실을 이유와 함께 던진다(LLD-C). 응답은 플래그가 꺼진 동안 기존 502 그대로다.
    with pytest.raises(RunOpenRejected) as rejected:
        await chat_svc.ensure_run_for_call(current_chat(), mid, cid, cuid, call_id)
    assert rejected.value.reason is RunOpenReason.UPSTREAM_UNAVAILABLE
    assert len(sent) == 1
    original_path, original = sent[0]
    assert original["json"]["locale"] == "hi"
    assert original["json"]["voiceId"] == "33333333-3333-4333-8333-333333333333"
    async with factory() as db:
        intent = await db.get(CallFinalizationIntent, call_id)
        assert intent.run_id is None and intent.session_attempt_count == 1
        assert intent.session_request["body"] == original["json"]
        await update_account_locale(db, mid, preferred_locale="en-US")
        voice = await db.scalar(select(CharacterVoiceLanguage).where(
            CharacterVoiceLanguage.character_voice_id == bundle_id,
            CharacterVoiceLanguage.language == "hi",
        ))
        voice.voice_id = UUID("44444444-4444-4444-8444-444444444444")
        await db.execute(text("UPDATE call_finalization_intent SET session_available_at=clock_timestamp()-interval '1 second' WHERE call_id=:id"), {"id":call_id})
        await db.commit()
    assert await chat_svc._content_locale_for(mid) == "en"
    assert await worker.run_one_due(current_chat(), factory, call_id=call_id, prefer_session=True)
    assert sent == [(original_path, original), (original_path, original)]
    async with factory() as db:
        intent = await db.get(CallFinalizationIntent, call_id)
        assert intent.run_id == "stage-c-run" and intent.session_attempt_count == 2
        assert intent.session_request["body"] == original["json"]
        assert intent.session_idempotency_key == original["extra_headers"]["Idempotency-Key"]
        assert (await db.get(Member, mid)).preferred_locale == "en-US"


@pytest.mark.asyncio
async def test_post_drop_seed_load_twice_preserves_catalog_and_member(dropped_runtime, monkeypatch):
    from scripts import seed
    factory, engine, _ = dropped_runtime
    monkeypatch.setattr(seed, "_engine", lambda: engine)
    with engine.begin() as connection:
        # 회원 번호는 거래 당사자 번호라 당사자를 먼저 만든다(ADR-0034).
        member_id = connection.exec_driver_sql(
            "WITH p AS (INSERT INTO party DEFAULT VALUES RETURNING id) "
            "INSERT INTO member (id,nickname,preferred_locale,status) "
            "SELECT id,'preserve','hi-IN','active' FROM p RETURNING id"
        ).scalar()
        before_characters = _rows(connection, "SELECT id,handle,character_uid,is_active FROM character ORDER BY id")
        before_stages = _rows(connection, "SELECT id,character_id,stage_uid,mode,turn_limit FROM character_stage ORDER BY id")
    assert seed.cmd_load(seed.DEFAULT_PATH, replace=False, dry_run=False) == 0
    with engine.connect() as connection:
        first_characters = _rows(connection, "SELECT id,handle,character_uid,is_active FROM character ORDER BY id")
        first_stages = _rows(connection, "SELECT id,character_id,stage_uid,mode,turn_limit FROM character_stage ORDER BY id")
        first_terms = _rows(connection, "SELECT id,doc_key,version,body FROM terms_document ORDER BY id")
    assert first_characters and first_stages and first_terms
    # The fresh fixture must gain catalog rows: a successful no-op seed cannot
    # satisfy repeat-load preservation merely by leaving two empty snapshots.
    assert first_characters != before_characters
    assert first_stages != before_stages
    assert seed.cmd_load(seed.DEFAULT_PATH, replace=False, dry_run=False) == 0
    with engine.connect() as connection:
        assert _rows(connection, "SELECT id,handle,character_uid,is_active FROM character ORDER BY id") == first_characters
        assert _rows(connection, "SELECT id,character_id,stage_uid,mode,turn_limit FROM character_stage ORDER BY id") == first_stages
        assert _rows(connection, "SELECT id,doc_key,version,body FROM terms_document ORDER BY id") == first_terms
        assert connection.execute(text("SELECT nickname,preferred_locale FROM member WHERE id=:id"), {"id":member_id}).one() == ("preserve","hi-IN")


def test_postgres_lock_timeout_aborts_without_forcing_other_transaction(pg_schema):
    engine, schema = pg_schema
    _legacy_schema(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("INSERT INTO member (nickname,preferred_locale) VALUES ('keep','hi-IN')")
    with engine.connect() as blocker:
        with blocker.begin():
            blocker.exec_driver_sql("LOCK TABLE member IN ACCESS SHARE MODE")
            with pytest.raises(OperationalError) as raised:
                with engine.begin() as contender:
                    _apply(contender, "upgrade")
            assert isinstance(raised.value.orig, psycopg.errors.LockNotAvailable)
            assert blocker.exec_driver_sql("SELECT nickname,preferred_locale,content_locale FROM member").one() == ("keep","hi-IN","ko")
            assert "content_locale" in {
                col["name"] for col in inspect(blocker).get_columns("member", schema=schema)
            }
    with engine.begin() as connection:
        _apply(connection, "upgrade")
        assert "content_locale" not in {
            col["name"] for col in inspect(connection).get_columns("member", schema=schema)
        }


def test_postgres_alembic_version_and_atomic_rejection_then_round_trip(pg_schema):
    engine, schema = pg_schema
    with engine.connect() as connection:
        _migrate(connection, BASE_REVISION)
        assert connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar() == BASE_REVISION
        connection.exec_driver_sql("INSERT INTO member (nickname,preferred_locale,content_locale) VALUES ('unconverted',NULL,'hi')")
        connection.commit()
    with pytest.raises(RuntimeError, match="Unconverted member locales"):
        with engine.connect() as connection:
            _migrate(connection, DROP_REVISION)
    with engine.begin() as connection:
        assert connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar() == BASE_REVISION
        assert connection.exec_driver_sql("SELECT preferred_locale,content_locale FROM member WHERE nickname='unconverted'").one() == (None,"hi")
        assert "ck_member_content_locale" in {
            check["name"] for check in inspect(connection).get_check_constraints("member", schema=schema)
        }
        connection.exec_driver_sql("UPDATE member SET preferred_locale='hi-IN' WHERE nickname='unconverted'")
    with engine.connect() as connection:
        _migrate(connection, DROP_REVISION)
        assert connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar() == DROP_REVISION
        assert connection.exec_driver_sql("SELECT preferred_locale FROM member WHERE nickname='unconverted'").scalar() == "hi-IN"
        assert "content_locale" not in {
            col["name"] for col in inspect(connection).get_columns("member", schema=schema)
        }
        connection.commit()
        _migrate(connection, BASE_REVISION, downgrade=True)
        assert connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar() == BASE_REVISION
        assert connection.exec_driver_sql("SELECT preferred_locale,content_locale FROM member WHERE nickname='unconverted'").one() == ("hi-IN","hi")
        connection.commit()
