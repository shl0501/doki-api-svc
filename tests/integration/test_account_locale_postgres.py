"""Stage B writes on both DB shapes, plus explicit historical Stage A repairs."""

import asyncio
import importlib
import json
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.member.member import Member
from app.services.member.preferences import (
    account_locale_for_member, read_account_locale, update_account_locale,
)
from tests.integration.test_call_finalization_postgres import pg_factory as _pg_factory

pg_factory = _pg_factory
pytestmark = pytest.mark.asyncio


@pytest.fixture
def repair_service():
    return importlib.import_module("app.services.member.locale_reconciliation")


@pytest.fixture
def stage_a_tool(repair_service, monkeypatch):
    """Only historical runner tests substitute A metadata; real CLI tests never do."""
    tool = importlib.import_module("scripts.reconcile_member_locales")
    monkeypatch.setattr(tool, "Member", SimpleNamespace(__table__=repair_service._legacy_member))
    return tool


@pytest_asyncio.fixture(params=[True, False], ids=["historical-column", "column-removed"])
async def writer_schema(pg_factory, request):
    """B ORM creates the final schema; explicitly restore the unused A column when needed."""
    legacy_present = request.param
    if legacy_present:
        async with pg_factory.begin() as db:
            await db.execute(text("""ALTER TABLE member ADD COLUMN content_locale VARCHAR(16)
                NOT NULL DEFAULT 'ko' CHECK (content_locale IN ('ko', 'en', 'ja', 'hi'))"""))
    async with pg_factory() as db:
        present = await db.scalar(text("""SELECT EXISTS (
            SELECT 1 FROM information_schema.columns
            WHERE table_schema=current_schema() AND table_name='member' AND column_name='content_locale'
        )"""))
    assert present is legacy_present
    return pg_factory, legacy_present


@pytest_asyncio.fixture
async def legacy_pg_factory():
    """Independent legacy table DDL: no dependency on the current Member ORM metadata."""
    url = os.getenv("FINALIZATION_TEST_DATABASE_URL")
    if not url:
        pytest.skip("FINALIZATION_TEST_DATABASE_URL is required for disposable PostgreSQL repair tests")
    schema = "locale_legacy_" + uuid4().hex
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    try:
        async with engine.begin() as conn:
            await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            await conn.execute(text("""CREATE TABLE member (
                id BIGINT PRIMARY KEY, preferred_locale VARCHAR(10),
                content_locale VARCHAR(16) NOT NULL DEFAULT 'ko',
                CHECK (preferred_locale IS NULL OR preferred_locale IN ('ko-KR', 'en-US', 'ja-JP', 'hi-IN')),
                CHECK (content_locale IN ('ko', 'en', 'ja', 'hi'))
            )"""))
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        try:
            async with engine.begin() as conn:
                await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        finally:
            await engine.dispose()


async def _parties(db, rows):
    """회원 번호는 거래 당사자 번호다. 지금 스키마(당사자 표가 있는 DB)에서는 당사자부터 넣는다."""
    if await db.scalar(text("SELECT to_regclass('party') IS NOT NULL")):
        await db.execute(text("INSERT INTO party (id) VALUES (:id)"), [dict(id=i) for i, _, _ in rows])


async def seed(factory, rows):
    """Legacy data setup; never used against the final table without its old column."""
    async with factory.begin() as db:
        await _parties(db, rows)
        await db.execute(text("INSERT INTO member (id, preferred_locale, content_locale) VALUES (:id,:p,:c)"),
                         [dict(id=i, p=p, c=c) for i, p, c in rows])


async def seed_writer(factory, rows, legacy_present):
    if legacy_present:
        await seed(factory, rows)
    else:
        async with factory.begin() as db:
            await _parties(db, rows)
            await db.execute(text("INSERT INTO member (id, preferred_locale) VALUES (:id,:p)"),
                             [dict(id=i, p=p) for i, p, _ in rows])


async def pairs(factory):
    async with factory() as db:
        return [tuple(row) for row in (await db.execute(text(
            "SELECT id, preferred_locale, content_locale FROM member ORDER BY id"
        ))).all()]


async def preferred_rows(factory):
    async with factory() as db:
        return [tuple(row) for row in (await db.execute(text(
            "SELECT id, preferred_locale FROM member ORDER BY id"
        ))).all()]


async def test_stage_b_orm_has_no_content_column():
    assert "content_locale" not in Member.__table__.c
    assert not hasattr(Member, "content_locale")
    assert Member.__table__.c.preferred_locale.nullable
    assert "ck_member_content_locale" not in {constraint.name for constraint in Member.__table__.constraints}


@pytest.mark.parametrize("preferred, old_content, expected", [
    (None, "hi", (None, "ko")),
    ("hi-IN", "ko", ("hi-IN", "hi")),
    ("en-US", "ja", ("en-US", "en")),
    ("ja-JP", "en", ("ja-JP", "ja")),
    ("ko-KR", "hi", ("ko-KR", "ko")),
])
async def test_stage_b_reader_ignores_historical_content(writer_schema, preferred, old_content, expected):
    factory, legacy_present = writer_schema
    await seed_writer(factory, [(1, preferred, old_content)], legacy_present)
    async with factory() as db:
        observed = await read_account_locale(db, 1)
        member = await db.get(Member, 1)
        projected = account_locale_for_member(member)
        assert (observed.preferred_locale, observed.content_locale) == expected
        assert projected == observed
        assert not hasattr(member, "content_locale")
        assert await read_account_locale(db, 99) is None
    assert await preferred_rows(factory) == [(1, preferred)]
    if legacy_present:
        assert await pairs(factory) == [(1, preferred, old_content)]


@pytest.mark.parametrize("preferred, content", [
    ("ko-KR", "ko"), ("en-US", "en"), ("ja-JP", "ja"), ("hi-IN", "hi"),
])
async def test_stage_b_writer_sends_only_preferred_assignment_even_when_value_equal(
    writer_schema, preferred, content,
):
    factory, legacy_present = writer_schema
    await seed_writer(factory, [(1, preferred, "ja")], legacy_present)
    statements = []

    def record(_conn, _cursor, statement, _params, _context, _executemany):
        if re.match(r"\s*UPDATE member\b", statement, re.I):
            statements.append(statement)

    engine = factory.kw["bind"]
    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        async with factory() as db:
            stale = await db.get(Member, 1)
            updated = await update_account_locale(db, 1, preferred_locale=preferred)
            assert updated is stale and updated.preferred_locale == preferred
            projected = account_locale_for_member(updated)
            assert (projected.preferred_locale, projected.content_locale) == (preferred, content)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    assert len(statements) == 1
    assignments = statements[0].split(" SET ", 1)[1].split(" WHERE ", 1)[0]
    assert re.search(r"\bpreferred_locale\s*=", assignments)
    assert "content_locale" not in statements[0]
    assert await preferred_rows(factory) == [(1, preferred)]
    if legacy_present:
        assert await pairs(factory) == [(1, preferred, "ja")]


async def test_stage_b_writer_keeps_historical_content_untouched(writer_schema):
    factory, legacy_present = writer_schema
    await seed_writer(factory, [(1, "hi-IN", "ko")], legacy_present)
    async with factory() as db:
        await update_account_locale(db, 1, preferred_locale="en-US")
    assert await preferred_rows(factory) == [(1, "en-US")]
    if legacy_present:
        assert await pairs(factory) == [(1, "en-US", "ko")]


async def wait_for_row_lock(factory, pid):
    async def blocked():
        while True:
            async with factory() as db:
                if await db.scalar(text("SELECT cardinality(pg_blocking_pids(:pid)) > 0"), {"pid": pid}):
                    return
            await asyncio.sleep(0.01)
    await asyncio.wait_for(blocked(), 5)


@pytest.mark.parametrize("initial, first_choice, last_choice, expected", [
    (("hi-IN", "ko"), "en-US", "hi-IN", ("hi-IN", "hi")),
    (("en-US", "hi"), "ja-JP", "hi-IN", ("hi-IN", "hi")),
    (("ja-JP", "en"), "hi-IN", "en-US", ("en-US", "en")),
])
async def test_concurrent_stale_b_writers_keep_last_committed_single_choice(
    writer_schema, monkeypatch, initial, first_choice, last_choice, expected,
):
    factory, legacy_present = writer_schema
    await seed_writer(factory, [(1, *initial), (2, None, "ko")], legacy_present)
    entered, release = asyncio.Event(), asyncio.Event()
    async with factory() as first, factory() as last:
        first_stale, last_stale = await first.get(Member, 1), await last.get(Member, 1)
        assert last_stale.preferred_locale == initial[0]
        pid = await last.scalar(text("SELECT pg_backend_pid()"))
        assert pid != await first.scalar(text("SELECT pg_backend_pid()"))
        commit = first.commit

        async def hold_first_commit():
            entered.set()
            await release.wait()
            await commit()

        monkeypatch.setattr(first, "commit", hold_first_commit)
        first_task = asyncio.create_task(update_account_locale(first, 1, preferred_locale=first_choice))
        last_task = None
        try:
            await asyncio.wait_for(entered.wait(), 5)
            last_task = asyncio.create_task(update_account_locale(last, 1, preferred_locale=last_choice))
            await wait_for_row_lock(factory, pid)
            assert not last_task.done()
            release.set()
            first_result = await asyncio.wait_for(first_task, 5)
            last_result = await asyncio.wait_for(last_task, 5)
            assert first_result is first_stale and last_result is last_stale
            assert first_result.preferred_locale == first_choice
            projected = account_locale_for_member(last_result)
            assert (projected.preferred_locale, projected.content_locale) == expected
        finally:
            release.set()
            tasks = [t for t in (first_task, last_task) if t is not None]
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    assert await preferred_rows(factory) == [(1, last_choice), (2, None)]
    if legacy_present:
        assert await pairs(factory) == [(1, last_choice, initial[1]), (2, None, "ko")]
    async with factory() as db:
        observed = await read_account_locale(db, 1)
        assert (observed.preferred_locale, observed.content_locale) == expected


async def test_rejected_b_writer_never_commits(writer_schema):
    factory, legacy_present = writer_schema
    await seed_writer(factory, [(1, "en-US", "ko")], legacy_present)
    async with factory.begin() as db:
        await db.execute(text("ALTER TABLE member ADD CONSTRAINT reject_hi CHECK (preferred_locale <> 'hi-IN')"))
    async with factory() as db:
        with pytest.raises(IntegrityError):
            await update_account_locale(db, 1, preferred_locale="hi-IN")
        await db.rollback()
    assert await preferred_rows(factory) == [(1, "en-US")]
    if legacy_present:
        assert await pairs(factory) == [(1, "en-US", "ko")]


async def test_b_new_member_insert_and_full_orm_select_work_in_both_schemas(writer_schema):
    factory, legacy_present = writer_schema
    async with factory.begin() as db:
        member = Member(nickname="new", preferred_locale=None)
        db.add(member)
        await db.flush()
        member_id = member.id
    async with factory() as db:
        restored = await db.get(Member, member_id)
        assert restored.nickname == "new" and restored.preferred_locale is None
        assert account_locale_for_member(restored).content_locale == "ko"
    if legacy_present:
        assert await pairs(factory) == [(member_id, None, "ko")]


@pytest.mark.parametrize("changed", [("en-US", "hi"), (None, "ja"), ("ja-JP", "ja")])
async def test_repair_skips_row_changed_since_candidate_read(legacy_pg_factory, repair_service, changed):
    await seed(legacy_pg_factory, [(1, None, "hi")])
    async with legacy_pg_factory() as reader:
        repair = (await repair_service.list_locale_repairs(reader, batch_size=500))[0]
        async with legacy_pg_factory.begin() as writer:
            await writer.execute(text("UPDATE member SET preferred_locale=:p, content_locale=:c WHERE id=1"),
                                 {"p": changed[0], "c": changed[1]})
        assert not await repair_service.apply_locale_repair(reader, repair)
        await reader.commit()
    assert await pairs(legacy_pg_factory) == [(1, *changed)]


async def test_historical_a_runner_reports_skipped_user_change_and_reruns_idempotently(
    legacy_pg_factory, repair_service, stage_a_tool, monkeypatch, tmp_path,
):
    await seed(legacy_pg_factory, [(1, None, "hi"), (2, "hi-IN", "ko"), (3, None, "ko")])
    apply_repair = repair_service.apply_locale_repair
    changed = False

    async def user_wins(db, repair):
        nonlocal changed
        if not changed:
            changed = True
            async with legacy_pg_factory.begin() as writer:
                # Simulate the historical A writer's atomic pair, not B's preferred-only writer.
                await writer.execute(text("UPDATE member SET preferred_locale='en-US', content_locale='en' WHERE id=1"))
        return await apply_repair(db, repair)

    monkeypatch.setattr(repair_service, "apply_locale_repair", user_wins)
    backup = tmp_path / "backup.jsonl"
    result = await stage_a_tool.run_reconciliation(legacy_pg_factory, environment="test", apply=True,
        expected_count=2, backup_file=backup, stage_a_fleet_confirmed=True)
    assert (result.candidates, result.committed, result.skipped) == (2, 1, 1)
    assert await pairs(legacy_pg_factory) == [(1, "en-US", "en"), (2, "hi-IN", "hi"), (3, None, "ko")]
    assert [json.loads(line)["member_id"] for line in backup.read_text().splitlines()] == [2]
    assert (await stage_a_tool.run_reconciliation(legacy_pg_factory, environment="test")).candidates == 0


async def test_postgres_count_mismatch_refuses_without_writes(legacy_pg_factory, stage_a_tool, tmp_path):
    await seed(legacy_pg_factory, [(1, None, "en")])
    backup = tmp_path / "backup"
    with pytest.raises(stage_a_tool.ReconciliationError, match="expected_count_mismatch") as error:
        await stage_a_tool.run_reconciliation(legacy_pg_factory, environment="test", apply=True,
            expected_count=2, backup_file=backup, stage_a_fleet_confirmed=True)
    assert error.value.result.committed == 0 and not backup.exists()
    assert await pairs(legacy_pg_factory) == [(1, None, "en")]


async def test_postgres_failed_batch_rolls_back_without_overcounting(legacy_pg_factory, stage_a_tool, tmp_path):
    await seed(legacy_pg_factory, [(i, "hi-IN", "ko") for i in range(1, 5)])
    async with legacy_pg_factory.begin() as db:
        await db.execute(text("ALTER TABLE member ADD CONSTRAINT reject_four CHECK (id <> 4 OR content_locale='ko')"))
    with pytest.raises(stage_a_tool.ReconciliationError, match="batch_failed") as error:
        await stage_a_tool.run_reconciliation(legacy_pg_factory, environment="test", apply=True,
            expected_count=4, backup_file=tmp_path / "backup", stage_a_fleet_confirmed=True, batch_size=2)
    assert error.value.result.committed == 2 and error.value.result.last_member_id == 2
    assert await pairs(legacy_pg_factory) == [(1, "hi-IN", "hi"), (2, "hi-IN", "hi"),
                                              (3, "hi-IN", "ko"), (4, "hi-IN", "ko")]


@pytest.mark.parametrize("legacy_present", [True, False], ids=["historical-column", "column-removed"])
async def test_standalone_b_cli_refuses_valid_url_even_with_historical_column(
    pg_factory, tmp_path, legacy_present,
):
    """Actual B subprocess, with no metadata sentinel and a valid disposable URL."""
    database = "locale_cli_" + uuid4().hex
    supplied_url = pg_factory.kw["bind"].url
    admin_engine = create_async_engine(supplied_url, isolation_level="AUTOCOMMIT")
    target_url = supplied_url.set(database=database)
    target_engine = None
    async with admin_engine.connect() as conn:
        await conn.execute(text(f'CREATE DATABASE "{database}"'))
    try:
        target_engine = create_async_engine(target_url)
        async with target_engine.begin() as conn:
            await conn.execute(text("""CREATE TABLE member (
                id BIGINT PRIMARY KEY, preferred_locale VARCHAR(10),
                content_locale VARCHAR(16) NOT NULL DEFAULT 'ko'
            )"""))
            await conn.execute(text("INSERT INTO member VALUES (1, 'hi-IN', 'ko'), (2, NULL, 'hi'), (3, NULL, 'ko')"))
            if not legacy_present:
                await conn.execute(text("ALTER TABLE member DROP COLUMN content_locale"))
        (tmp_path / ".env").write_text("DEBUG=not-a-bool\nJWT_SECRET=private-dotenv-secret\nPOSTGRES_HOST=example.invalid\n")
        env = {
            "PATH": os.environ["PATH"], "PYTHONPATH": str(Path(__file__).parents[2]),
            "DEBUG": "false", "JWT_SECRET": "private-test-secret",
            "POSTGRES_HOST": "example.invalid", "POSTGRES_PASSWORD": "private-app-password",
            "MEMBER_LOCALE_DATABASE_URL": target_url.render_as_string(hide_password=False),
        }

        async def run(*args):
            child = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "scripts.reconcile_member_locales", "--environment", "test", *args,
                cwd=tmp_path, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(child.communicate(), 15)
            assert b"private-test-secret" not in stdout + stderr
            assert b"private-dotenv-secret" not in stdout + stderr
            assert b"private-app-password" not in stdout + stderr
            assert child.returncode == 1
            assert not stdout
            result = json.loads(stderr)
            assert result["error"] == "stage_a_package_required"
            assert (result["candidates"], result["committed"], result["skipped"]) == (0, 0, 0)

        await run()
        backup = tmp_path / "backup.jsonl"
        await run("--apply", "--expected-count", "2", "--backup-file", str(backup), "--stage-a-fleet-confirmed")
        assert not backup.exists()
        async with target_engine.connect() as conn:
            if legacy_present:
                rows = (await conn.execute(text("SELECT id, preferred_locale, content_locale FROM member ORDER BY id"))).all()
                assert [tuple(row) for row in rows] == [(1, "hi-IN", "ko"), (2, None, "hi"), (3, None, "ko")]
            else:
                rows = (await conn.execute(text("SELECT id, preferred_locale FROM member ORDER BY id"))).all()
                assert [tuple(row) for row in rows] == [(1, "hi-IN"), (2, None), (3, None)]
    finally:
        if target_engine is not None:
            await target_engine.dispose()
        try:
            async with admin_engine.connect() as conn:
                await conn.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        finally:
            await admin_engine.dispose()
