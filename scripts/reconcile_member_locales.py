"""Stage A ONLY: conditional member locale reconciliation, defaulting to dry-run.

Run with ``python -m scripts.reconcile_member_locales --environment ENV`` and an
explicit MEMBER_LOCALE_DATABASE_URL (postgresql+asyncpg); the target never falls
back to application DB settings. Declarative model and repair imports do not
initialize the application's session/settings or read .env; unrelated application
credentials are not required. Import failures are sanitized. Apply requires
--apply --expected-count N
--backup-file PATH --stage-a-fleet-confirmed. Default batch size is 500.

The package gate rejects Stage B/C code even with the historical column present;
the DB gate checks that all legacy columns still exist. Neither proves the serving
fleet's version. Before setting --stage-a-fleet-confirmed, operators must verify
that ALL API servers, workers, direct writers and jobs run Stage A, and hold that
condition for the entire run. A Stage A binary MUST NOT be used against a B fleet.
No trustworthy fleet-version marker currently exists in the database.

The backup is exclusive 0600 JSONL containing only IDs and before/after locale
pairs, flushed and fsynced before each batch commit. It records attempted writes;
a failed/uncertain commit can leave records for an uncommitted batch. Recheck live
values before any restoration. Counts report confirmed commits only. On failure,
the active batch rolls back; previously committed batches remain. Rerun a dry-run
after races or failures, and use a NEW backup path for each apply until candidates
are zero. NULL/ko is normal. Do not rerun this tool after the fleet enters Stage B.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TextIO

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

# Keep argparse and explicit URL validation first. Lazy package exports let the
# model gate and repair helpers load without initializing application sessions;
# no shared configuration, caches or environment are changed by this tool.
Member = None
reconciliation = None


ENVIRONMENTS = ("local", "test", "dev", "staging", "production")


@dataclass(frozen=True, slots=True)
class ReconciliationResult:
    candidates: int = 0
    committed: int = 0
    skipped: int = 0
    last_member_id: int | None = None


class ReconciliationError(Exception):
    """Safe error codes and confirmed progress; never expose driver/URL details."""
    def __init__(self, code: str, result: ReconciliationResult | None = None):
        super().__init__(code)
        self.code = code
        self.result = result if result is not None else ReconciliationResult()


def _require_stage_a_package() -> None:
    global Member
    if Member is None:
        try:
            from app.models.member.member import Member as member_model
        except Exception:
            raise ReconciliationError("application_model_unavailable") from None
        Member = member_model
    if "content_locale" not in Member.__table__.c:
        raise ReconciliationError("stage_a_package_required")


@contextmanager
def _open_backup(path: Path):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        stream = os.fdopen(fd, "w", encoding="utf-8")
    except BaseException:
        os.close(fd)
        raise
    with stream:
        stream.flush()
        os.fsync(stream.fileno())
        # Persist the new directory entry too, before any DB commit can reference it.
        parent_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
        yield stream


def _write_batch_backup(stream: TextIO, repairs: list[reconciliation.LocaleRepair]) -> None:
    for repair in repairs:
        stream.write(json.dumps({
            "member_id": repair.member_id,
            "before_preferred_locale": repair.before_preferred_locale,
            "before_content_locale": repair.before_content_locale,
            "after_preferred_locale": repair.after.preferred_locale,
            "after_content_locale": repair.after.content_locale,
        }, separators=(",", ":")) + "\n")
    stream.flush()
    os.fsync(stream.fileno())


async def run_reconciliation(
    factory: async_sessionmaker, *, environment: str, batch_size: int = 500,
    apply: bool = False, expected_count: int | None = None,
    backup_file: Path | str | None = None, stage_a_fleet_confirmed: bool = False,
) -> ReconciliationResult:
    global reconciliation
    _require_stage_a_package()
    if environment not in ENVIRONMENTS or batch_size <= 0:
        raise ReconciliationError("invalid_options")
    if apply and (not stage_a_fleet_confirmed or expected_count is None
                  or expected_count < 0 or not backup_file):
        raise ReconciliationError("apply_gates_required")
    if reconciliation is None:
        try:
            from app.services.member import locale_reconciliation
        except Exception:
            raise ReconciliationError("repair_module_unavailable") from None
        reconciliation = locale_reconciliation
    result = ReconciliationResult()
    try:
        async with factory() as db:
            if not await reconciliation.legacy_locale_columns_present(db):
                raise ReconciliationError("legacy_columns_missing")
            result = replace(result, candidates=await reconciliation.count_locale_repairs(db))
    except ReconciliationError:
        raise
    except Exception:
        raise ReconciliationError("preflight_failed", result) from None
    if not apply:
        return result
    if result.candidates != expected_count:
        raise ReconciliationError("expected_count_mismatch", result)
    try:
        with _open_backup(Path(backup_file)) as backup:
            while True:
                async with factory() as db:
                    try:
                        repairs = await reconciliation.list_locale_repairs(
                            db, batch_size=batch_size, after_member_id=result.last_member_id,
                        )
                        if not repairs:
                            await db.rollback()
                            break
                        applied = []
                        for repair in repairs:
                            if await reconciliation.apply_locale_repair(db, repair):
                                applied.append(repair)
                        _write_batch_backup(backup, applied)
                        await db.commit()
                        # Update only after a successful commit, including the scan cursor.
                        result = replace(result,
                            committed=result.committed + len(applied),
                            skipped=result.skipped + len(repairs) - len(applied),
                            last_member_id=repairs[-1].member_id,
                        )
                    except BaseException:
                        await db.rollback()
                        raise
    except (Exception, asyncio.CancelledError):
        raise ReconciliationError("batch_failed", result) from None
    return result


def _positive(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def _nonnegative(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must be nonnegative")
    return number


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", choices=ENVIRONMENTS, required=True)
    parser.add_argument("--batch-size", type=_positive, default=500)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    parser.add_argument("--expected-count", type=_nonnegative)
    parser.add_argument("--backup-file", type=Path)
    parser.add_argument("--stage-a-fleet-confirmed", action="store_true",
        help="Operator attestation: ALL serving instances and writers are Stage A for the entire run; DB column presence is not proof")
    args = parser.parse_args(argv)
    if args.apply and (args.expected_count is None or args.backup_file is None or not args.stage_a_fleet_confirmed):
        parser.error("--apply requires --expected-count, --backup-file and --stage-a-fleet-confirmed")

    async def execute(url):
        engine = create_async_engine(url, echo=False, hide_parameters=True)
        try:
            return await run_reconciliation(async_sessionmaker(engine, expire_on_commit=False),
                environment=args.environment, batch_size=args.batch_size, apply=args.apply,
                expected_count=args.expected_count, backup_file=args.backup_file,
                stage_a_fleet_confirmed=args.stage_a_fleet_confirmed)
        finally:
            await engine.dispose()

    try:
        raw_url = os.environ.get("MEMBER_LOCALE_DATABASE_URL", "").strip()
        if not raw_url:
            print("MEMBER_LOCALE_DATABASE_URL is required; application DB settings are never used", file=sys.stderr)
            return 1
        url = make_url(raw_url)
        if url.drivername != "postgresql+asyncpg":
            raise ReconciliationError("async_postgresql_url_required")
        _require_stage_a_package()
        result = asyncio.run(execute(url))
    except ReconciliationError as error:
        print(json.dumps({"environment": args.environment, "error": error.code, **asdict(error.result)}), file=sys.stderr)
        return 1
    except Exception:
        print("connection_failed", file=sys.stderr)
        return 1
    print(json.dumps({"environment": args.environment, "mode": "apply" if args.apply else "dry-run", **asdict(result)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
