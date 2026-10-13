"""Stage A repair safety, using an explicit legacy schema independent of Member ORM."""

import importlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import pytest_asyncio
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session
from app.models.member.member import Member


@pytest.mark.parametrize("apply", [False, True])
async def test_production_b_tool_refuses_before_database_access(monkeypatch, tmp_path, apply):
    production_tool = importlib.import_module("scripts.reconcile_member_locales")
    monkeypatch.setattr(production_tool, "Member", Member)

    def forbidden_factory():
        pytest.fail("Stage B package accessed the database before its package gate")

    with pytest.raises(production_tool.ReconciliationError, match="stage_a_package_required"):
        await production_tool.run_reconciliation(forbidden_factory, environment="test", apply=apply,
            expected_count=0, backup_file=tmp_path / "backup", stage_a_fleet_confirmed=True)
    assert not (tmp_path / "backup").exists()


@pytest.fixture
def repair_service():
    return importlib.import_module("app.services.member.locale_reconciliation")


@pytest.fixture
def tool():
    return importlib.import_module("scripts.reconcile_member_locales")


@pytest.fixture
def stage_a_tool(tool, repair_service, monkeypatch):
    """Exercise the historical A runner against legacy tables, never the real B package.

    This test-only metadata sentinel represents the old code package's column
    shape. The real CLI subprocess and production-package tests have no sentinel.
    """
    monkeypatch.setattr(tool, "Member", SimpleNamespace(__table__=repair_service._legacy_member))
    return tool


@pytest_asyncio.fixture
async def legacy_factory(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'legacy.db'}")
    async with engine.begin() as conn:
        await conn.execute(text("""
            CREATE TABLE member (
                id BIGINT PRIMARY KEY, preferred_locale VARCHAR(10),
                content_locale VARCHAR(16) NOT NULL DEFAULT 'ko',
                nickname VARCHAR(255)
            )
        """))
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def seed(factory, rows):
    async with factory.begin() as db:
        await db.execute(text("""
            INSERT INTO member (id, preferred_locale, content_locale, nickname)
            VALUES (:id, :preferred, :content, 'private nickname')
        """), [dict(id=i, preferred=p, content=c) for i, p, c in rows])


async def pairs(factory):
    async with factory() as db:
        return [tuple(row) for row in (await db.execute(text(
            "SELECT id, preferred_locale, content_locale FROM member ORDER BY id"
        ))).all()]


@pytest.mark.parametrize("preferred, content, target", [
    ("hi-IN", "ko", ("hi-IN", "hi")),
    ("en-US", "ja", ("en-US", "en")),
    (None, "en", ("en-US", "en")),
    (None, "ja", ("ja-JP", "ja")),
    (None, "hi", ("hi-IN", "hi")),
    (None, "ko", None),
    ("ko-KR", "ko", None),
    ("en-US", "en", None),
    ("ja-JP", "ja", None),
    ("hi-IN", "hi", None),
    ("ko-KR", "hi", ("ko-KR", "ko")),
    ("ja-JP", "en", ("ja-JP", "ja")),
])
def test_plan_preserves_explicit_choices_and_nondefault_unset_language(
    repair_service, preferred, content, target,
):
    repair = repair_service.plan_locale_repair(42, preferred_locale=preferred, content_locale=content)
    if target is None:
        assert repair is None
    else:
        assert repair.member_id == 42
        assert (repair.before_preferred_locale, repair.before_content_locale) == (preferred, content)
        assert (repair.after.preferred_locale, repair.after.content_locale) == target


@pytest.mark.parametrize("preferred, content", [("fr-FR", "ko"), (None, "fr"), ("hi-IN", "fr")])
def test_plan_rejects_invalid_legacy_values(repair_service, preferred, content):
    with pytest.raises(ValueError):
        repair_service.plan_locale_repair(1, preferred_locale=preferred, content_locale=content)


async def test_apply_has_no_commit_and_is_idempotent(repair_service, legacy_factory):
    await seed(legacy_factory, [(1, None, "hi"), (2, "en-US", "ja")])
    repair = repair_service.plan_locale_repair(1, preferred_locale=None, content_locale="hi")
    async with legacy_factory() as db:
        assert await repair_service.apply_locale_repair(db, repair)
        assert not await repair_service.apply_locale_repair(db, repair)
        await db.rollback()
    assert await pairs(legacy_factory) == [(1, None, "hi"), (2, "en-US", "ja")]
    async with legacy_factory.begin() as db:
        assert await repair_service.apply_locale_repair(db, repair)
    assert await pairs(legacy_factory) == [(1, "hi-IN", "hi"), (2, "en-US", "ja")]


@pytest.mark.parametrize("preferred, content", [("en-US", "hi"), (None, "en"), ("ja-JP", "ja")])
async def test_apply_checks_both_original_values(repair_service, legacy_factory, preferred, content):
    await seed(legacy_factory, [(1, None, "hi")])
    repair = repair_service.plan_locale_repair(1, preferred_locale=None, content_locale="hi")
    async with legacy_factory.begin() as db:
        await db.execute(text("UPDATE member SET preferred_locale=:p, content_locale=:c WHERE id=1"),
                         dict(p=preferred, c=content))
    async with legacy_factory.begin() as db:
        assert not await repair_service.apply_locale_repair(db, repair)
        missing = repair_service.plan_locale_repair(99, preferred_locale=None, content_locale="hi")
        assert not await repair_service.apply_locale_repair(db, missing)
    assert await pairs(legacy_factory) == [(1, preferred, content)]


async def test_dry_run_counts_candidates_and_never_writes(stage_a_tool, legacy_factory, tmp_path):
    original = [(1, "hi-IN", "ko"), (2, None, "hi"), (3, None, "ko"), (4, "en-US", "en")]
    await seed(legacy_factory, original)
    backup = tmp_path / "backup.jsonl"
    result = await stage_a_tool.run_reconciliation(legacy_factory, environment="test", backup_file=backup)
    assert result.candidates == 2 and result.committed == 0 and result.skipped == 0
    assert await pairs(legacy_factory) == original
    assert not backup.exists()


@pytest.mark.parametrize("options", [
    {},
    {"stage_a_fleet_confirmed": True},
    {"stage_a_fleet_confirmed": True, "expected_count": 1},
    {"expected_count": 1, "backup_file": "unused"},
])
async def test_apply_requires_all_gates_before_database_access(stage_a_tool, options):
    def forbidden_factory():
        pytest.fail("Invalid apply must be rejected before opening a database session")
    with pytest.raises(stage_a_tool.ReconciliationError):
        await stage_a_tool.run_reconciliation(forbidden_factory, environment="test", apply=True, **options)


async def test_expected_count_mismatch_refuses_before_backup_or_write(stage_a_tool, legacy_factory, tmp_path):
    await seed(legacy_factory, [(1, "hi-IN", "ko")])
    backup = tmp_path / "backup.jsonl"
    with pytest.raises(stage_a_tool.ReconciliationError, match="expected_count_mismatch") as error:
        await stage_a_tool.run_reconciliation(legacy_factory, environment="test", apply=True,
            expected_count=2, backup_file=backup, stage_a_fleet_confirmed=True)
    assert error.value.result.candidates == 1 and error.value.result.committed == 0
    assert await pairs(legacy_factory) == [(1, "hi-IN", "ko")]
    assert not backup.exists()


@pytest.mark.parametrize("kind", ["file", "symlink"])
async def test_backup_is_exclusive_and_never_overwrites(stage_a_tool, legacy_factory, tmp_path, kind):
    await seed(legacy_factory, [(1, "hi-IN", "ko")])
    existing = tmp_path / "existing"
    existing.write_text("keep me")
    backup = existing if kind == "file" else tmp_path / "link"
    if kind == "symlink":
        backup.symlink_to(existing)
    with pytest.raises(stage_a_tool.ReconciliationError):
        await stage_a_tool.run_reconciliation(legacy_factory, environment="test", apply=True,
            expected_count=1, backup_file=backup, stage_a_fleet_confirmed=True)
    assert existing.read_text() == "keep me"
    assert await pairs(legacy_factory) == [(1, "hi-IN", "ko")]


async def test_backup_is_private_and_fsynced_before_each_batch_commit(
    stage_a_tool, legacy_factory, tmp_path, monkeypatch,
):
    await seed(legacy_factory, [(1, "hi-IN", "ko"), (2, None, "en"), (3, None, "ko")])
    backup = tmp_path / "backup.jsonl"
    flushed_sizes, commits = [], []
    original_fsync = os.fsync

    def fsync(fd):
        original_fsync(fd)
        if stat.S_ISREG(os.fstat(fd).st_mode):
            flushed_sizes.append(os.fstat(fd).st_size)

    def before_commit(_session):
        assert stat.S_IMODE(backup.stat().st_mode) == 0o600
        assert flushed_sizes and flushed_sizes[-1] == backup.stat().st_size
        records = [json.loads(line) for line in backup.read_text().splitlines()]
        commits.append(len(records))

    monkeypatch.setattr(os, "fsync", fsync)
    event.listen(Session, "before_commit", before_commit)
    try:
        result = await stage_a_tool.run_reconciliation(legacy_factory, environment="test", apply=True,
            expected_count=2, backup_file=backup, stage_a_fleet_confirmed=True, batch_size=1)
    finally:
        event.remove(Session, "before_commit", before_commit)
    assert commits == [1, 2]
    assert result.committed == 2 and result.skipped == 0
    assert await pairs(legacy_factory) == [(1, "hi-IN", "hi"), (2, "en-US", "en"), (3, None, "ko")]
    records = [json.loads(line) for line in backup.read_text().splitlines()]
    assert records == [
        {"member_id": 1, "before_preferred_locale": "hi-IN", "before_content_locale": "ko",
         "after_preferred_locale": "hi-IN", "after_content_locale": "hi"},
        {"member_id": 2, "before_preferred_locale": None, "before_content_locale": "en",
         "after_preferred_locale": "en-US", "after_content_locale": "en"},
    ]
    second = await stage_a_tool.run_reconciliation(legacy_factory, environment="test")
    assert second.candidates == 0


async def test_failed_batch_rolls_back_and_reports_only_prior_commits(stage_a_tool, legacy_factory, tmp_path):
    original = [(i, "hi-IN", "ko") for i in range(1, 5)]
    await seed(legacy_factory, original)
    async with legacy_factory.begin() as db:
        await db.execute(text("""CREATE TRIGGER fail_four BEFORE UPDATE ON member WHEN OLD.id=4
            BEGIN SELECT RAISE(ABORT, 'private database failure'); END"""))
    with pytest.raises(stage_a_tool.ReconciliationError, match="batch_failed") as error:
        await stage_a_tool.run_reconciliation(legacy_factory, environment="test", apply=True,
            expected_count=4, backup_file=tmp_path / "backup", stage_a_fleet_confirmed=True, batch_size=2)
    assert error.value.result.committed == 2 and error.value.result.last_member_id == 2
    assert await pairs(legacy_factory) == [(1, "hi-IN", "hi"), (2, "hi-IN", "hi"), *original[2:]]
    assert "private database failure" not in str(error.value)


async def test_commit_failure_does_not_count_the_failed_batch(stage_a_tool, legacy_factory, tmp_path):
    await seed(legacy_factory, [(1, "hi-IN", "ko"), (2, "hi-IN", "ko")])
    commits = 0

    def fail_second_commit(_session):
        nonlocal commits
        commits += 1
        if commits == 2:
            raise RuntimeError("private connection details")

    event.listen(Session, "before_commit", fail_second_commit)
    try:
        with pytest.raises(stage_a_tool.ReconciliationError) as error:
            await stage_a_tool.run_reconciliation(legacy_factory, environment="test", apply=True,
                expected_count=2, backup_file=tmp_path / "backup", stage_a_fleet_confirmed=True, batch_size=1)
    finally:
        event.remove(Session, "before_commit", fail_second_commit)
    assert error.value.result.committed == 1 and error.value.result.last_member_id == 1
    assert await pairs(legacy_factory) == [(1, "hi-IN", "hi"), (2, "hi-IN", "ko")]


async def test_fsync_failure_prevents_commit(stage_a_tool, legacy_factory, tmp_path, monkeypatch):
    await seed(legacy_factory, [(1, "hi-IN", "ko")])
    original_fsync = os.fsync

    def fail_nonempty_backup(fd):
        if stat.S_ISREG(os.fstat(fd).st_mode) and os.fstat(fd).st_size:
            raise OSError("disk full")
        original_fsync(fd)

    monkeypatch.setattr(os, "fsync", fail_nonempty_backup)
    with pytest.raises(stage_a_tool.ReconciliationError) as error:
        await stage_a_tool.run_reconciliation(legacy_factory, environment="test", apply=True,
            expected_count=1, backup_file=tmp_path / "backup", stage_a_fleet_confirmed=True)
    assert error.value.result.committed == 0
    assert await pairs(legacy_factory) == [(1, "hi-IN", "ko")]


async def test_default_batch_bound_is_500_actual_candidates(stage_a_tool, legacy_factory, tmp_path):
    await seed(legacy_factory, [(i, "hi-IN", "ko") for i in range(1, 502)])
    batch_sizes = []
    backup = tmp_path / "backup"

    def before_commit(_session):
        total = len(backup.read_text().splitlines())
        batch_sizes.append(total - sum(batch_sizes))

    event.listen(Session, "before_commit", before_commit)
    try:
        result = await stage_a_tool.run_reconciliation(legacy_factory, environment="test", apply=True,
            expected_count=501, backup_file=backup, stage_a_fleet_confirmed=True)
    finally:
        event.remove(Session, "before_commit", before_commit)
    assert batch_sizes == [500, 1] and result.committed == 501


async def test_cli_column_gate_refuses_stage_c_schema(stage_a_tool, legacy_factory, tmp_path):
    async with legacy_factory.begin() as db:
        await db.execute(text("ALTER TABLE member DROP COLUMN content_locale"))
    with pytest.raises(stage_a_tool.ReconciliationError, match="legacy_columns_missing") as error:
        await stage_a_tool.run_reconciliation(legacy_factory, environment="test", apply=True,
            expected_count=0, backup_file=tmp_path / "backup", stage_a_fleet_confirmed=True)
    assert error.value.result.committed == 0 and not (tmp_path / "backup").exists()


async def test_tool_refuses_stage_b_package_with_legacy_database_column(tool, legacy_factory, monkeypatch):
    await seed(legacy_factory, [(1, None, "hi")])
    monkeypatch.setattr(tool, "Member", Member)
    with pytest.raises(tool.ReconciliationError, match="stage_a_package_required"):
        await tool.run_reconciliation(legacy_factory, environment="test")
    assert await pairs(legacy_factory) == [(1, None, "hi")]


def test_cli_requires_environment_and_never_falls_back_to_app_database(tool, monkeypatch, capsys):
    with pytest.raises(SystemExit) as error:
        tool.main([])
    assert error.value.code == 2
    monkeypatch.delenv("MEMBER_LOCALE_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://user:private-password@example.invalid/app")
    assert tool.main(["--environment", "test"]) == 1
    output = capsys.readouterr()
    assert "MEMBER_LOCALE_DATABASE_URL" in output.err
    assert "private-password" not in output.err + output.out


@pytest.mark.parametrize("args", [["--batch-size", "0"], ["--expected-count", "-1"],
                                  ["--apply"], ["--dry-run", "--apply"]])
def test_cli_rejects_invalid_options_without_connecting(tool, args, monkeypatch):
    monkeypatch.setenv("MEMBER_LOCALE_DATABASE_URL", "postgresql+asyncpg://invalid/no-connection")
    with pytest.raises(SystemExit) as error:
        tool.main(["--environment", "test", *args])
    assert error.value.code == 2


def test_cli_sanitizes_invalid_connection_url(tool, monkeypatch, capsys):
    monkeypatch.setenv("MEMBER_LOCALE_DATABASE_URL", "invalid://user:private-password@example.invalid/db")
    assert tool.main(["--environment", "test"]) == 1
    output = capsys.readouterr()
    assert "private-password" not in output.err + output.out


@pytest.mark.parametrize("args, expected_status", [(["--help"], 0), (["--environment", "test"], 1)])
def test_standalone_cli_sanitizes_startup_without_application_secrets(args, expected_status):
    process = subprocess.run(
        [sys.executable, "-m", "scripts.reconcile_member_locales", *args],
        cwd=Path(__file__).parents[2],
        env={"PATH": os.environ["PATH"], "DEBUG": "false", "JWT_SECRET": "private-test-secret",
             "MEMBER_LOCALE_DATABASE_URL": "invalid://user:private-password@example.invalid/db"},
        capture_output=True, text=True, timeout=10,
    )
    assert process.returncode == expected_status
    assert "Traceback" not in process.stdout + process.stderr
    assert "private-test-secret" not in process.stdout + process.stderr
    assert "private-password" not in process.stdout + process.stderr


def test_standalone_missing_explicit_url_never_loads_broken_dotenv(tmp_path):
    (tmp_path / ".env").write_text("DEBUG=not-a-bool\nJWT_SECRET=private-dotenv-secret\n")
    process = subprocess.run(
        [sys.executable, "-m", "scripts.reconcile_member_locales", "--environment", "test"],
        cwd=tmp_path, env={"PATH": os.environ["PATH"], "PYTHONPATH": str(Path(__file__).parents[2])},
        capture_output=True, text=True, timeout=10,
    )
    assert process.returncode == 1
    assert "MEMBER_LOCALE_DATABASE_URL is required" in process.stderr
    assert "private-dotenv-secret" not in process.stderr
    assert "Traceback" not in process.stderr


def test_legacy_model_and_repair_imports_do_not_initialize_application_services(tmp_path):
    (tmp_path / ".env").write_text("DEBUG=not-a-bool\nJWT_SECRET=private-dotenv-secret\n")
    script = """
import sys
from app.db.base import Base
from app.models.member.member import Member
from app.services.member import locale_reconciliation
assert Member.__table__.c.preferred_locale.nullable
assert locale_reconciliation.plan_locale_repair(1, preferred_locale=None, content_locale='hi').after.preferred_locale == 'hi-IN'
for name in ('app.db.session', 'app.config', 'app.services.member.delete',
             'app.services.member.profile', 'app.services.member.upsert', 'app.services.storage.s3'):
    assert name not in sys.modules, name
print('isolated-model-and-repair-imports')
"""
    process = subprocess.run([sys.executable, "-c", script], cwd=tmp_path,
        env={"PATH": os.environ["PATH"], "PYTHONPATH": str(Path(__file__).parents[2]),
             "DEBUG": "false", "JWT_SECRET": "private-test-secret"},
        capture_output=True, text=True, timeout=10)
    assert process.returncode == 0, "Model/repair import still initializes an unrelated application dependency"
    assert process.stdout.strip() == "isolated-model-and-repair-imports"
    assert not process.stderr


@pytest.mark.parametrize("session_import", [
    "import app.db.session", "from app.db import engine",
    "from app.db import AsyncSessionLocal", "from app.db import get_db",
])
def test_actual_session_import_still_validates_normal_application_settings(tmp_path, session_import):
    script = f"""
import sys
import app.db
from pydantic import ValidationError
assert 'app.db.session' not in sys.modules
try:
    {session_import}
except ValidationError as error:
    assert 'JWT_SECRET' in str(error)
    print('normal-session-validation-retained')
else:
    raise AssertionError('Production session settings validation was bypassed')
"""
    process = subprocess.run([sys.executable, "-c", script], cwd=tmp_path,
        env={"PATH": os.environ["PATH"], "PYTHONPATH": str(Path(__file__).parents[2]),
             "DEBUG": "false", "JWT_SECRET": "private-test-secret"},
        capture_output=True, text=True, timeout=10)
    assert process.returncode == 0, "Session export failed to preserve normal settings validation"
    assert process.stdout.strip() == "normal-session-validation-retained"
    assert not process.stderr


def test_lazy_member_exports_preserve_public_function_identities(tmp_path):
    script = """
import sys
import app.services.member as package
assert 'app.db.session' not in sys.modules
assert package.__all__ == ['get_or_create_social_member', 'get_me', 'delete_me']
from app.services.member import get_or_create_social_member, get_me, delete_me
from app.services.member.upsert import get_or_create_social_member as upsert
from app.services.member.profile import get_me as profile
from app.services.member.delete import delete_me as delete
assert (get_or_create_social_member, get_me, delete_me) == (upsert, profile, delete)
assert 'app.db.session' not in sys.modules
assert 'app.config' not in sys.modules
print('public-member-exports-preserved')
"""
    process = subprocess.run([sys.executable, "-c", script], cwd=tmp_path,
        env={"PATH": os.environ["PATH"], "PYTHONPATH": str(Path(__file__).parents[2]),
             "DEBUG": "false", "JWT_SECRET": "private-test-secret"},
        capture_output=True, text=True, timeout=10)
    assert process.returncode == 0, "Public member exports no longer resolve to their original functions"
    assert process.stdout.strip() == "public-member-exports-preserved"
    assert not process.stderr
