"""콘텐츠 시드: 현재 DB의 콘텐츠 데이터를 JSON 번들로 뽑고, 빈 DB에 그대로 채운다.

다른 사람이 레포를 받아 `docker compose up` + `alembic upgrade head` 만 한 상태에서
이 번들을 넣으면 캐릭터·미디어·클립·갤러리·쇼츠가 원본과 같은 id 로 들어간다.
회원·대화·로그처럼 사람마다 다른(그리고 개인정보인) 테이블은 담지 않는다.

실행:
  uv run python -m scripts.seed export                 # 현재 DB → data/seed/content.json
  uv run python -m scripts.seed load                   # 번들 → DB (멱등, 이미 있는 id 는 건너뜀)
  uv run python -m scripts.seed load --replace         # 시드 테이블을 비우고 다시 채움
  uv run python -m scripts.seed info                   # 번들 vs 현재 DB 행 수 비교

사전 조건: Postgres 기동(`docker compose up -d postgres`) + `uv run alembic upgrade head`.
접속 정보는 앱과 같은 .env(POSTGRES_*)를 쓴다.

번들은 모델(Base.metadata)이 아니라 실제 DB 를 reflect 해서 만든다. 모델에 아직
반영되지 않은 컬럼(예: character_media.stage_id)도 같이 실려야 하기 때문이다.
넣을 때는 양쪽에 공통으로 있는 컬럼만 쓰므로, 번들이 조금 앞서거나 뒤처져도 들어간다.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import MetaData, Table, create_engine, delete, func, inspect, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.types import Date, DateTime, Numeric, Time, Uuid

from app.config import get_settings

FORMAT = "dokilabs-seed/1"
DEFAULT_PATH = Path("data/seed/content.json")

#: 번들에 담는 테이블. "이 서비스의 콘텐츠"이지 "이 DB 를 쓴 사람의 흔적"이 아닌 것만 넣는다.
#: 실제 삽입 순서는 여기 적힌 순서가 아니라 reflect 한 FK 의존성 순으로 정해진다.
SEED_TABLES = [
    "voice",
    "character",
    "character_chapter",
    "character_stage",
    "character_stage_intro",
    "media",
    "file_store",
    "tag",
    "media_tag",
    "character_media",
    "character_photo",
    "character_action",
    "character_clip",
    "character_clip_slot",
    "character_clip_trigger",
    "character_video",
    "character_video_trigger",
    "gallery",
    "gallery_media",
    "shorts",
    "credit_package",
]

#: 일부러 뺀 테이블. 회원 식별·인증·대화 내용·집계 로그는 사람마다 다르고 개인정보다.
EXCLUDED_TABLES = [
    "member",
    "member_auth",
    "member_social_auth",
    "member_device",
    "member_character",
    "member_photo_unlock",
    "auth_session",
    "chatting_room",
    "chatting_history",
    "chatting_media",
    "chat_stream_turn",
    "video_chatting",
    "character_follow",
    "character_swipe",
    "gallery_like",
    "shorts_like",
    "credit_history",
    "credit_lot",
    "user_credit",
    "payment",
    "event_log",
    "alembic_version",
]


def _engine() -> Engine:
    return create_engine(get_settings().database_url_sync, pool_pre_ping=True)


def _connect_or_die(engine: Engine):
    try:
        conn = engine.connect()
        conn.execute(select(1))
        return conn
    except OperationalError as exc:
        s = get_settings()
        print(
            f"✗ DB에 연결할 수 없습니다: {s.postgres_host}:{s.postgres_port}/{s.postgres_db}\n"
            "  Postgres가 떠 있는지 확인하세요: docker compose up -d postgres\n"
            f"  ({exc.orig})",
            file=sys.stderr,
        )
        raise SystemExit(2) from exc


def _reflect(engine: Engine, names: list[str]) -> tuple[MetaData, list[Table]]:
    """요청한 테이블 중 DB에 실제로 있는 것만 reflect 하고 FK 의존성 순으로 돌려준다."""
    present = set(inspect(engine).get_table_names())
    wanted = [n for n in names if n in present]
    meta = MetaData()
    meta.reflect(bind=engine, only=wanted)
    ordered = [t for t in meta.sorted_tables if t.name in wanted]
    return meta, ordered


def _encode(value: Any) -> Any:
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        raise TypeError("바이너리 컬럼은 시드에 담지 않는다")
    return value


def _decode(value: Any, column) -> Any:
    """JSON 문자열을 컬럼 타입에 맞는 파이썬 값으로 되돌린다(드라이버 의존을 없앤다)."""
    if value is None or not isinstance(value, str):
        return value
    kind = column.type
    if isinstance(kind, Uuid):
        return uuid.UUID(value)
    if isinstance(kind, DateTime):
        return datetime.fromisoformat(value)
    if isinstance(kind, Date):
        return date.fromisoformat(value)
    if isinstance(kind, Time):
        return time.fromisoformat(value)
    if isinstance(kind, Numeric) and not kind.asdecimal:
        return value
    if isinstance(kind, Numeric):
        return Decimal(value)
    return value


def _alembic_revision(conn) -> str | None:
    if "alembic_version" not in inspect(conn.engine).get_table_names():
        return None
    return conn.scalar(select(Table("alembic_version", MetaData(), autoload_with=conn.engine).c.version_num))


def _load_bundle(path: Path) -> dict[str, Any]:
    if not path.exists():
        print(f"✗ 시드 번들이 없습니다: {path}\n  먼저 export를 실행하거나 --file로 경로를 주세요.", file=sys.stderr)
        raise SystemExit(2)
    bundle = json.loads(path.read_text(encoding="utf-8"))
    if bundle.get("format") != FORMAT:
        print(f"✗ 알 수 없는 시드 형식입니다: {bundle.get('format')!r} (기대: {FORMAT})", file=sys.stderr)
        raise SystemExit(2)
    return bundle


def cmd_export(path: Path, tables: list[str], stamp: str) -> int:
    engine = _engine()
    conn = _connect_or_die(engine)
    with conn:
        _, ordered = _reflect(engine, tables)
        missing = [t for t in tables if t not in {x.name for x in ordered}]

        payload: dict[str, Any] = {}
        total = 0
        for table in ordered:
            columns = [c.name for c in table.columns]
            rows = []
            for row in conn.execute(select(table).order_by(*table.primary_key.columns)).mappings():
                rows.append([_encode(row[c]) for c in columns])
            payload[table.name] = {"columns": columns, "rows": rows}
            total += len(rows)
            print(f"  {table.name:<28} {len(rows):>6} rows")

        bundle = {
            "format": FORMAT,
            "exported_at": stamp,
            "alembic_revision": _alembic_revision(conn),
            "table_order": [t.name for t in ordered],
            "tables": payload,
        }

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(bundle, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    size_mb = path.stat().st_size / 1024 / 1024
    print(f"✓ 내보내기 완료: {len(payload)}개 테이블 · 총 {total} rows → {path} ({size_mb:.1f} MB)")
    if missing:
        print(f"  (DB에 없어 건너뜀 {len(missing)}개: {', '.join(missing)})")
    return 0


def _reset_sequences(conn, table: Table) -> None:
    """explicit id 로 넣었으므로 시퀀스를 max(id) 뒤로 밀어 준다(Postgres 전용)."""
    if conn.engine.dialect.name != "postgresql":
        return
    for column in table.primary_key.columns:
        seq = conn.exec_driver_sql(
            "SELECT pg_get_serial_sequence(%s, %s)", (table.name, column.name)
        ).scalar()
        if not seq:
            continue
        conn.exec_driver_sql(
            f'SELECT setval(%s, COALESCE((SELECT MAX("{column.name}") FROM "{table.name}"), 1), '
            f'(SELECT MAX("{column.name}") FROM "{table.name}") IS NOT NULL)',
            (seq,),
        )


def cmd_load(path: Path, *, replace: bool, dry_run: bool) -> int:
    bundle = _load_bundle(path)
    engine = _engine()
    conn = _connect_or_die(engine)

    names = bundle.get("table_order") or list(bundle["tables"])
    _, ordered = _reflect(engine, names)
    if not ordered:
        print("✗ 시드 테이블이 DB에 하나도 없습니다. `uv run alembic upgrade head` 를 먼저 실행하세요.", file=sys.stderr)
        return 2

    rev = bundle.get("alembic_revision")
    with conn:
        current = _alembic_revision(conn)
        if rev and current and rev != current:
            print(f"! 마이그레이션 리비전이 다릅니다: 번들 {rev} / DB {current}")
            print("  공통 컬럼만 넣으므로 대개 문제없지만, 값이 빠질 수 있습니다.")

        if dry_run:
            print("(dry-run: 아무것도 쓰지 않습니다)")

        # 위의 revision 조회로 트랜잭션이 이미 열려 있다(autobegin). 그대로 이어 쓰고
        # 끝에서 한 번에 commit 한다 — 중간에 실패하면 아무것도 남지 않는다.
        try:
            if replace:
                print("! --replace: 시드 테이블의 기존 행을 모두 지웁니다(참조하던 회원·대화 행도 함께 사라질 수 있습니다).")
                for table in reversed(ordered):
                    if not dry_run:
                        conn.execute(delete(table))

            inserted_total = 0
            skipped_total = 0
            for table in ordered:
                spec = bundle["tables"].get(table.name)
                if not spec or not spec["rows"]:
                    continue

                db_cols = {c.name: c for c in table.columns}
                common = [c for c in spec["columns"] if c in db_cols]
                dropped = [c for c in spec["columns"] if c not in db_cols]
                index = {c: i for i, c in enumerate(spec["columns"])}

                pk = [c.name for c in table.primary_key.columns]
                existing: set[Any] = set()
                if pk and not replace:
                    existing = {
                        tuple(r) for r in conn.execute(select(*table.primary_key.columns)).all()
                    }

                payload = []
                skipped = 0
                for raw in spec["rows"]:
                    if pk and existing:
                        key = tuple(raw[index[c]] for c in pk if c in index)
                        if len(key) == len(pk) and key in existing:
                            skipped += 1
                            continue
                    payload.append(
                        {c: _decode(raw[index[c]], db_cols[c]) for c in common}
                    )

                if payload and not dry_run:
                    for start in range(0, len(payload), 500):
                        conn.execute(table.insert(), payload[start : start + 500])
                    _reset_sequences(conn, table)

                inserted_total += len(payload)
                skipped_total += skipped
                note = f" (컬럼 {len(dropped)}개 무시: {', '.join(dropped)})" if dropped else ""
                print(f"  {table.name:<28} +{len(payload):<6} skip {skipped:<6}{note}")

            if dry_run:
                conn.rollback()
                raise _Rollback()
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    print(f"✓ 적재 완료: {inserted_total} rows 삽입 · {skipped_total} rows 건너뜀 (이미 존재)")
    return 0


class _Rollback(Exception):
    """dry-run 에서 트랜잭션을 되돌리기 위한 신호."""


def cmd_info(path: Path) -> int:
    bundle = _load_bundle(path)
    engine = _engine()
    conn = _connect_or_die(engine)
    with conn:
        present = set(inspect(engine).get_table_names())
        meta = MetaData()
        print(f"번들: {path} (exported_at={bundle.get('exported_at')}, revision={bundle.get('alembic_revision')})")
        print(f"  {'table':<28} {'seed':>7} {'db':>7}")
        seed_total = db_total = 0
        for name in bundle.get("table_order") or list(bundle["tables"]):
            n_seed = len(bundle["tables"][name]["rows"])
            seed_total += n_seed
            if name in present:
                table = Table(name, meta, autoload_with=engine)
                n_db = conn.scalar(select(func.count()).select_from(table)) or 0
            else:
                n_db = -1
            db_total += max(n_db, 0)
            print(f"  {name:<28} {n_seed:>7} {'(없음)' if n_db < 0 else n_db:>7}")
        print(f"  {'합계':<28} {seed_total:>7} {db_total:>7}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="seed", description=__doc__)
    parser.add_argument("--file", "--path", dest="path", help=f"시드 번들 경로(기본 {DEFAULT_PATH})")
    sub = parser.add_subparsers(dest="command", required=True)

    p_export = sub.add_parser("export", help="현재 DB의 콘텐츠 데이터를 번들로 저장")
    p_export.add_argument("--tables", help="쉼표로 구분한 테이블 목록(기본: 콘텐츠 테이블 전체)")

    p_load = sub.add_parser("load", help="번들을 DB에 적재(멱등)")
    p_load.add_argument("--replace", action="store_true", help="시드 테이블을 비우고 다시 채운다")
    p_load.add_argument("--dry-run", action="store_true", help="쓰지 않고 결과만 출력")

    sub.add_parser("info", help="번들과 현재 DB의 행 수 비교")

    args = parser.parse_args(argv)
    path = Path(args.path) if args.path else DEFAULT_PATH

    if args.command == "export":
        tables = [t.strip() for t in args.tables.split(",") if t.strip()] if args.tables else SEED_TABLES
        stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        return cmd_export(path, tables, stamp)
    if args.command == "load":
        try:
            return cmd_load(path, replace=args.replace, dry_run=args.dry_run)
        except _Rollback:
            print("✓ dry-run 완료: 변경 없음")
            return 0
    if args.command == "info":
        return cmd_info(path)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
