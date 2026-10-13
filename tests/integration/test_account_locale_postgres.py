"""Stage A writer and conditional repair races on explicit disposable PostgreSQL."""

import asyncio
import importlib
import json
import os
import re
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from app.models.member.member import Member
from app.services.member.preferences import read_account_locale, update_account_locale
from tests.integration.test_call_finalization_postgres import pg_factory as _pg_factory

pg_factory = _pg_factory
pytestmark = pytest.mark.asyncio


@pytest.fixture
def repair_service():
    return importlib.import_module("app.services.member.locale_reconciliation")


@pytest.fixture
def tool():
    return importlib.import_module("scripts.reconcile_member_locales")


async def seed(factory, rows):
    async with factory.begin() as db:
        await db.execute(text("INSERT INTO member (id, preferred_locale, content_locale) VALUES (:id,:p,:c)"),
                         [dict(id=i, p=p, c=c) for i, p, c in rows])


async def pairs(factory):
    async with factory() as db:
        return [tuple(row) for row in (await db.execute(text(
            "SELECT id, preferred_locale, content_locale FROM member ORDER BY id"
        ))).all()]


@pytest.mark.parametrize("preferred, content", [
    ("ko-KR", "ko"), ("en-US", "en"), ("ja-JP", "ja"), ("hi-IN", "hi"),
])
async def test_stage_a_writer_sends_both_assignments_even_when_values_equal(
    pg_factory, preferred, content,
):
    await seed(pg_factory, [(1, preferred, content)])
    statements = []

    def record(_conn, _cursor, statement, _params, _context, _executemany):
        if re.match(r"\s*UPDATE member\b", statement, re.I):
            statements.append(statement)

    engine = pg_factory.kw["bind"]
    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        async with pg_factory() as db:
            stale = await db.get(Member, 1)
            updated = await update_account_locale(db, 1, preferred_locale=preferred)
            assert updated is stale
            assert (updated.preferred_locale, updated.content_locale) == (preferred, content)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)
    assert len(statements) == 1
    assignments = statements[0].split(" SET ", 1)[1].split(" WHERE ", 1)[0]
    assert re.search(r"\bpreferred_locale\s*=", assignments)
    assert re.search(r"\bcontent_locale\s*=", assignments)
    assert await pairs(pg_factory) == [(1, preferred, content)]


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
])
async def test_concurrent_stale_writers_keep_last_committed_complete_choice(
    pg_factory, monkeypatch, initial, first_choice, last_choice, expected,
):
    await seed(pg_factory, [(1, *initial), (2, None, "ko")])
    entered, release = asyncio.Event(), asyncio.Event()
    async with pg_factory() as first, pg_factory() as last:
        first_stale, last_stale = await first.get(Member, 1), await last.get(Member, 1)
        assert (last_stale.preferred_locale, last_stale.content_locale) == initial
        pid = await last.scalar(text("SELECT pg_backend_pid()"))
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
            await wait_for_row_lock(pg_factory, pid)
            assert not last_task.done()
            release.set()
            first_result = await asyncio.wait_for(first_task, 5)
            last_result = await asyncio.wait_for(last_task, 5)
            assert first_result is first_stale and last_result is last_stale
            assert (last_result.preferred_locale, last_result.content_locale) == expected
        finally:
            release.set()
            tasks = [t for t in (first_task, last_task) if t is not None]
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    assert await pairs(pg_factory) == [(1, *expected), (2, None, "ko")]
    async with pg_factory() as db:
        observed = await read_account_locale(db, 1)
        assert (observed.preferred_locale, observed.content_locale) == expected


async def test_rejected_writer_never_partially_commits(pg_factory):
    await seed(pg_factory, [(1, "en-US", "ko")])
    async with pg_factory.begin() as db:
        await db.execute(text("ALTER TABLE member ADD CONSTRAINT reject_hi CHECK (preferred_locale <> 'hi-IN')"))
    async with pg_factory() as db:
        with pytest.raises(IntegrityError):
            await update_account_locale(db, 1, preferred_locale="hi-IN")
        await db.rollback()
    assert await pairs(pg_factory) == [(1, "en-US", "ko")]


@pytest.mark.parametrize("changed", [("en-US", "hi"), (None, "ja"), ("ja-JP", "ja")])
async def test_repair_skips_row_changed_since_candidate_read(pg_factory, repair_service, changed):
    await seed(pg_factory, [(1, None, "hi")])
    async with pg_factory() as reader:
        repair = (await repair_service.list_locale_repairs(reader, batch_size=500))[0]
        async with pg_factory.begin() as writer:
            await writer.execute(text("UPDATE member SET preferred_locale=:p, content_locale=:c WHERE id=1"),
                                 {"p": changed[0], "c": changed[1]})
        assert not await repair_service.apply_locale_repair(reader, repair)
        await reader.commit()
    assert await pairs(pg_factory) == [(1, *changed)]


async def test_runner_reports_skipped_user_change_and_reruns_idempotently(
    pg_factory, repair_service, tool, monkeypatch, tmp_path,
):
    await seed(pg_factory, [(1, None, "hi"), (2, "hi-IN", "ko"), (3, None, "ko")])
    apply_repair = repair_service.apply_locale_repair
    changed = False

    async def user_wins(db, repair):
        nonlocal changed
        if not changed:
            changed = True
            async with pg_factory() as writer:
                await update_account_locale(writer, 1, preferred_locale="en-US")
        return await apply_repair(db, repair)

    monkeypatch.setattr(repair_service, "apply_locale_repair", user_wins)
    backup = tmp_path / "backup.jsonl"
    result = await tool.run_reconciliation(pg_factory, environment="test", apply=True,
        expected_count=2, backup_file=backup, stage_a_fleet_confirmed=True)
    assert (result.candidates, result.committed, result.skipped) == (2, 1, 1)
    assert await pairs(pg_factory) == [(1, "en-US", "en"), (2, "hi-IN", "hi"), (3, None, "ko")]
    assert [json.loads(line)["member_id"] for line in backup.read_text().splitlines()] == [2]
    assert (await tool.run_reconciliation(pg_factory, environment="test")).candidates == 0


async def test_postgres_count_mismatch_refuses_without_writes(pg_factory, tool, tmp_path):
    await seed(pg_factory, [(1, None, "en")])
    backup = tmp_path / "backup"
    with pytest.raises(tool.ReconciliationError, match="expected_count_mismatch") as error:
        await tool.run_reconciliation(pg_factory, environment="test", apply=True,
            expected_count=2, backup_file=backup, stage_a_fleet_confirmed=True)
    assert error.value.result.committed == 0 and not backup.exists()
    assert await pairs(pg_factory) == [(1, None, "en")]


async def test_postgres_failed_batch_rolls_back_without_overcounting(pg_factory, tool, tmp_path):
    await seed(pg_factory, [(i, "hi-IN", "ko") for i in range(1, 5)])
    async with pg_factory.begin() as db:
        await db.execute(text("ALTER TABLE member ADD CONSTRAINT reject_four CHECK (id <> 4 OR content_locale='ko')"))
    with pytest.raises(tool.ReconciliationError, match="batch_failed") as error:
        await tool.run_reconciliation(pg_factory, environment="test", apply=True,
            expected_count=4, backup_file=tmp_path / "backup", stage_a_fleet_confirmed=True, batch_size=2)
    assert error.value.result.committed == 2 and error.value.result.last_member_id == 2
    assert await pairs(pg_factory) == [(1, "hi-IN", "hi"), (2, "hi-IN", "hi"),
                                       (3, "hi-IN", "ko"), (4, "hi-IN", "ko")]


async def test_standalone_cli_uses_only_dedicated_url_with_invalid_jwt_and_dotenv(pg_factory, tmp_path):
    """Real CLI dry-run/apply in its own disposable DB, without the conftest environment."""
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
            assert b"application_model_unavailable" not in stderr, "Valid dedicated URL still loads unrelated application settings"
            assert b"repair_module_unavailable" not in stderr, "Repair import still loads unrelated member services"
            assert b"private-test-secret" not in stdout + stderr
            assert b"private-dotenv-secret" not in stdout + stderr
            assert b"private-app-password" not in stdout + stderr
            assert child.returncode == 0, "CLI failed to reach its explicitly supplied disposable database"
            assert not stderr
            return json.loads(stdout)

        dry_run = await run()
        assert (dry_run["mode"], dry_run["candidates"], dry_run["committed"]) == ("dry-run", 2, 0)
        async with target_engine.connect() as conn:
            assert [tuple(row) for row in (await conn.execute(text(
                "SELECT id, preferred_locale, content_locale FROM member ORDER BY id"
            ))).all()] == [(1, "hi-IN", "ko"), (2, None, "hi"), (3, None, "ko")]
        backup = tmp_path / "backup.jsonl"
        applied = await run("--apply", "--expected-count", "2", "--backup-file", str(backup), "--stage-a-fleet-confirmed")
        assert (applied["mode"], applied["committed"], applied["skipped"]) == ("apply", 2, 0)
        async with target_engine.connect() as conn:
            assert [tuple(row) for row in (await conn.execute(text(
                "SELECT id, preferred_locale, content_locale FROM member ORDER BY id"
            ))).all()] == [(1, "hi-IN", "hi"), (2, "hi-IN", "hi"), (3, None, "ko")]
        assert len(backup.read_text().splitlines()) == 2
        assert (await run())["candidates"] == 0
    finally:
        if target_engine is not None:
            await target_engine.dispose()
        try:
            async with admin_engine.connect() as conn:
                await conn.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        finally:
            await admin_engine.dispose()
