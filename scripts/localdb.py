"""로컬 미러 DB: Docker Postgres의 구조·데이터를 로컬 SQLite 파일로 복제한다.

로컬 미러는 앱 모델(Base.metadata)로 만든다. Stage B 배포 중 실제 DB에 남은 폐기 예정 컬럼은 미러에 포함하지 않으며, 양쪽에 존재하는 컬럼만 복사한다.
동기화는 Docker Postgres(원본)의 모든 테이블 행을 로컬 SQLite로 전량 복제한다(full replace).

실행:
  uv run python -m scripts.localdb init          # 로컬 미러 스키마 생성(빈 구조)
  uv run python -m scripts.localdb sync          # Docker DB → 로컬 미러 전량 동기화
  uv run python -m scripts.localdb info          # 로컬 미러 테이블별 행 수

사전 조건(sync): Docker Postgres 기동(`docker compose up -d postgres`) + `alembic upgrade head`.
미러 경로 기본값: data/local_mirror.sqlite (환경변수 LOCAL_MIRROR_PATH 또는 --path로 변경).
"""

from __future__ import annotations

import argparse
import os
import sys
import warnings
from pathlib import Path

from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError, SAWarning

# app.models를 임포트해야 Base.metadata에 전체 테이블이 등록된다.
import app.models  # noqa: F401
from app.config import get_settings
from app.db.base import Base

DEFAULT_MIRROR_PATH = Path("data/local_mirror.sqlite")


def _mirror_path(arg_path: str | None) -> Path:
    raw = arg_path or os.environ.get("LOCAL_MIRROR_PATH") or str(DEFAULT_MIRROR_PATH)
    return Path(raw)


def _mirror_engine(path: Path) -> Engine:
    path.parent.mkdir(parents=True, exist_ok=True)
    return create_engine(f"sqlite:///{path}")


def _source_engine() -> Engine:
    """Docker Postgres(원본)에 붙는 동기 엔진. 호스트에서는 localhost:5432로 노출된다."""
    settings = get_settings()
    return create_engine(settings.database_url_sync, pool_pre_ping=True)


def _ordered_tables():
    """FK 의존성 순으로 정렬된 테이블(순환은 best-effort로 끊어짐).

    chatting_history↔chatting_room 순환 FK 경고는 sqlite에선 무해하므로 억제한다.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SAWarning)
        return list(Base.metadata.sorted_tables)


def _reset_schema(engine: Engine, *, drop: bool) -> None:
    """미러 스키마를 앱 모델 기준으로 (재)생성. 순환 FK 관련 SAWarning은 억제."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SAWarning)
        if drop:
            Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)


def cmd_init(path: Path) -> int:
    _reset_schema(_mirror_engine(path), drop=False)
    n = len(Base.metadata.tables)
    print(f"✓ 로컬 미러 스키마 생성 완료: {path} ({n}개 테이블)")
    return 0


def cmd_sync(path: Path) -> int:
    try:
        source = _source_engine()
        with source.connect() as conn:
            conn.execute(select(1))
    except OperationalError as exc:
        settings = get_settings()
        print(
            "✗ 원본 DB에 연결할 수 없습니다: "
            f"{settings.postgres_host}:{settings.postgres_port}/{settings.postgres_db}\n"
            "  Docker Postgres가 떠 있는지 확인하세요: docker compose up -d postgres\n"
            f"  ({exc.orig})",
            file=sys.stderr,
        )
        return 2

    # 미러를 원본 구조로 새로 만든다(전량 교체). 미러 구조는 항상 최신 앱 모델 기준.
    dest = _mirror_engine(path)
    _reset_schema(dest, drop=True)

    # 원본이 마이그레이션에서 뒤처져 있을 수 있어, 원본에 실제 존재하는 테이블·컬럼만 복제한다.
    # 미러의 나머지 컬럼은 기본값/NULL로 남는다(구조는 항상 최신 앱 모델 기준).
    insp = inspect(source)
    source_tables = set(insp.get_table_names())

    total_rows = 0
    copied: list[str] = []
    skipped: list[str] = []
    with source.connect() as src_conn, dest.begin() as dst_conn:
        for table in _ordered_tables():
            if table.name not in source_tables:
                skipped.append(table.name)
                continue
            src_cols = {c["name"] for c in insp.get_columns(table.name)}
            common = [col for col in table.columns if col.name in src_cols]
            if not common:
                skipped.append(table.name)
                continue
            rows = [
                dict(r) for r in src_conn.execute(select(*common)).mappings().all()
            ]
            if rows:
                dst_conn.execute(table.insert(), rows)
            total_rows += len(rows)
            copied.append(table.name)
            print(f"  {table.name:<28} {len(rows):>6} rows")

    print(f"✓ 동기화 완료: {len(copied)}개 테이블 복제 · 총 {total_rows} rows → {path}")
    if skipped:
        print(f"  (원본에 없어 건너뜀 {len(skipped)}개: {', '.join(skipped)})")
    return 0


def cmd_info(path: Path) -> int:
    if not path.exists():
        print(f"✗ 로컬 미러가 없습니다: {path}\n  먼저 init 또는 sync를 실행하세요.", file=sys.stderr)
        return 2
    engine = _mirror_engine(path)
    total = 0
    with engine.connect() as conn:
        for table in _ordered_tables():
            count = conn.scalar(select(func.count()).select_from(table)) or 0
            total += count
            print(f"  {table.name:<28} {count:>6} rows")
    print(f"총 {len(Base.metadata.tables)}개 테이블 · {total} rows · {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="localdb", description=__doc__)
    parser.add_argument("--path", help="로컬 미러 SQLite 경로(기본 data/local_mirror.sqlite)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init", help="로컬 미러 스키마 생성(빈 구조)")
    sub.add_parser("sync", help="Docker DB → 로컬 미러 전량 동기화")
    sub.add_parser("info", help="로컬 미러 테이블별 행 수")
    args = parser.parse_args(argv)

    path = _mirror_path(args.path)
    if args.command == "init":
        return cmd_init(path)
    if args.command == "sync":
        return cmd_sync(path)
    if args.command == "info":
        return cmd_info(path)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
