"""콘텐츠 시드: 빈 DB 를 서비스 가능한 상태로 채운다. 시드는 두 종류다.

1. 스냅샷 번들 `data/seed/content.json` — 캐릭터·미디어·클립·갤러리·쇼츠·상품.
   백오피스에서 만든 콘텐츠라 원저작 도구가 DB 이고, export 로 뽑아 load 로 같은 id
   그대로 넣는다. 회원 구매·권한·크레딧 원장은 포함하지 않는다.
2. authored 약관 `data/seed/terms/*.md` — 원저작 도구가 레포다. (doc_key, version) 별
   파일 하나가 정본이고, load 는 없는 버전만 넣고 있는 버전은 내용이 같은지만 확인한다.
   회원이 동의한 본문이 법적 증빙이라 절대 덮어쓰거나 지우지 않는다. `--replace` 와
   `export` 는 약관에 손대지 않는다.

회원·대화·로그처럼 사람마다 다른(그리고 개인정보인) 테이블은 어느 쪽에도 담지 않는다.

번들에는 CDN 절대 URL 이 없다 — DB 는 상대 키(file_store.key)만 갖고 응답 시점에
storage.public_url() 이 CDN_BASE_URL 을 붙인다(ADR-0007). 그래서 어느 환경의 DB 에서
뽑았든 다른 환경에 그대로 들어간다.

실행:
  uv run python -m scripts.seed export                 # 현재 DB → data/seed/content.json
  uv run python -m scripts.seed load                   # 번들 + 약관 → DB (멱등)
  uv run python -m scripts.seed load --replace         # 번들 테이블을 비우고 다시 채움(약관 제외)
  uv run python -m scripts.seed info                   # 번들·약관 vs 현재 DB 비교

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
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import MetaData, Table, create_engine, delete, func, inspect, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.types import Date, DateTime, Numeric, Time, Uuid

from app.config import get_settings

FORMAT = "dokilabs-seed/1"
DEFAULT_PATH = Path("data/seed/content.json")

# 2026-09-21 dev 미디어 검수 결과. 운영 콘텐츠 스냅샷은 그대로 보존하고,
# dev.dokilabs.com 시드 적재 때만 선택 항목을 제외한다. 마이그레이션이 먼저 DB를
# 정리해도 바로 뒤의 seed job이 원본 스냅샷을 되살리지 않게 하는 정책이다.
DEV_MEDIA_REVIEW_REMOVED_MEDIA_IDS = frozenset(
    {
        1025,
        1026,
        1027,
        1163,
        1164,
        1168,
        1170,
        1171,
        1577,
        1699,
        1701,
        1724,
        1737,
        1740,
        1741,
        1742,
        1743,
    }
)
DEV_MEDIA_REVIEW_REMOVED_GALLERY_IDS = frozenset(
    {32, 84, 86, 107, 121, 124, 125, 126, 127}
)
DEV_MEDIA_REVIEW_REMOVED_SHORTS_IDS = frozenset(
    {11, 61, 63, 81, 89, 102, 105, 106, 107, 108}
)

# 2026-10-04 dev 콘텐츠 검수 결과(게시물 22개, 숏츠 3개).
#
# 위 세 집합과 따로 두는 이유: 저 집합은 묶음 게시물을 분리해 **번호를 매기기 전에**
# 빠진다. 여기에 더하면 분리 번호가 전부 다시 매겨져 dev 에 이미 떠 있는 게시물의 id 가
# 밀린다(좋아요가 엉뚱한 게시물에 붙는다). 이 집합은 번호를 매긴 **뒤에** 빠진다 —
# 남는 게시물의 id 는 그대로다. 마이그레이션 104 와 같은 목록이어야 한다.
DEV_CONTENT_REVIEW_LATE_REMOVED_MEDIA_IDS = frozenset(
    {993, 1046, 1047, 1055, 1057, 1101, 1102, 1103, 1104, 1105, 1115, 1116, 1117, 1118, 1124, 1125, 1131, 1132, 1166, 1167, 1182, 1721}
)

#: 스냅샷 번들에 담는 테이블. "이 서비스의 콘텐츠"이지 "이 DB 를 쓴 사람의 흔적"이 아닌 것만
#: 넣는다. 실제 삽입 순서는 여기 적힌 순서가 아니라 reflect 한 FK 의존성 순으로 정해진다.
#: 약관(terms_document)은 여기 넣지 않는다 — AUTHORED_TABLES 참고.
SEED_TABLES = [
    "character_voice",
    "character_voice_language",
    "character",
    "character_stage",
    "character_stage_intro_page",
    "character_stage_intro_panel",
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
    "product",
    "product_shorts",
    "credit_package",
]

#: 일부러 뺀 테이블. 회원 식별·인증·대화 내용·집계 로그는 사람마다 다르고 개인정보다.
EXCLUDED_TABLES = [
    "call_finalization_intent",
    "chat_run_finalization",
    "member",
    "member_auth",
    "member_social_auth",
    "member_device",
    "member_character",
    "member_stage_settlement",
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
    "credit_lot_movement",
    "user_credit",
    "member_product_purchase",
    "member_shorts_entitlement",
    "payment",
    "event_log",
    "alembic_version",
]

#: authored 시드. 정본이 DB 스냅샷이 아니라 레포의 파일이고, 버전이 불변이라 번들의
#: "id 기준 skip · --replace 로 비움" 방식이 맞지 않는 테이블. 로더가 따로 있다(load_terms).
AUTHORED_TABLES = ["terms_document"]

TERMS_FORMAT = "dokilabs-terms/1"
TERMS_FORMAT_LOCALIZED = "dokilabs-terms/2"
DEFAULT_TERMS_DIR = Path("data/seed/terms")
TERMS_TABLE = "terms_document"
#: 프론트(TERMS_DOC_KEY_MAP)와 맞춘 문서 키. `privacy` 는 분리 전 통합 문서(v1)다.
TERMS_DOC_KEYS = frozenset(
    {
        "terms_of_service",
        "privacy_policy",
        "privacy_consent",
        "marketing",
        "privacy",
        # 결제·본인확인 시점 동의 문서 (documents_v2 참고)
        "payment_terms",
        "payment_privacy_consent",
        "payment_third_party",
        "identity_privacy_consent",
    }
)
_TERMS_META_KEYS = (
    "format",
    "doc_key",
    "version",
    "consent_version",
    "title",
    "is_required",
    "effective_at",
    "retired_at",
)
_TERMS_LOCALIZED_META_KEYS = (
    "format",
    "doc_key",
    "version",
    "consent_version",
    "locale",
    "jurisdiction",
    "title",
    "is_required",
    "effective_at",
    "retired_at",
)
_TERMS_SEPARATOR = "\n---\n"
#: 이미 게시된 버전과 파일을 대조하는 필드. 다르면 파일이 잘못된 것이지 DB 를 고칠 일이 아니다.
_TERMS_VERIFY_FIELDS = ("title", "body", "is_required", "consent_version", "effective_at")


class TermsSeedError(RuntimeError):
    """약관 파일이 잘못됐거나 DB 의 게시본과 어긋난다. 사람이 봐야 한다."""


@dataclass(frozen=True)
class TermsSeed:
    """`data/seed/terms/<doc_key>.v<version>.md` 한 파일."""

    doc_key: str
    version: int
    consent_version: int
    title: str
    body: str
    is_required: bool
    effective_at: date
    retired_at: date | None
    locale: str = "ko-KR"
    jurisdiction: str = "KR"

    @property
    def key(self) -> tuple[str, int, str, str]:
        return (self.doc_key, self.version, self.locale, self.jurisdiction)

    @property
    def filename(self) -> str:
        if self.locale != "ko-KR" or self.jurisdiction != "KR":
            return (
                f"{self.doc_key}.{self.locale}.{self.jurisdiction}.v{self.version}.md"
            )
        return f"{self.doc_key}.v{self.version}.md"


def render_terms_file(doc: TermsSeed) -> str:
    """파일 형식: JSON 헤더, `---` 한 줄, 본문 그대로, 끝에 개행 하나. LF 만 쓴다."""
    localized = doc.locale != "ko-KR" or doc.jurisdiction != "KR"
    meta = {
        "format": TERMS_FORMAT_LOCALIZED if localized else TERMS_FORMAT,
        "doc_key": doc.doc_key,
        "version": doc.version,
        "consent_version": doc.consent_version,
        **(
            {"locale": doc.locale, "jurisdiction": doc.jurisdiction}
            if localized
            else {}
        ),
        "title": doc.title,
        "is_required": doc.is_required,
        "effective_at": doc.effective_at.isoformat(),
        "retired_at": doc.retired_at.isoformat() if doc.retired_at else None,
    }
    return json.dumps(meta, ensure_ascii=False, indent=1) + _TERMS_SEPARATOR + doc.body + "\n"


def parse_terms_text(text: str, *, name: str) -> TermsSeed:
    """`render_terms_file` 의 역함수. CRLF 로 체크아웃돼도 같은 결과를 낸다."""
    if text.startswith("﻿"):
        raise TermsSeedError(f"{name}: BOM 이 있습니다. UTF-8(BOM 없음)으로 저장하세요.")
    text = text.replace("\r\n", "\n")
    head, sep, body = text.partition(_TERMS_SEPARATOR)
    if not sep:
        raise TermsSeedError(f"{name}: 헤더와 본문을 나누는 '---' 줄이 없습니다.")
    try:
        meta = json.loads(head)
    except json.JSONDecodeError as exc:
        raise TermsSeedError(f"{name}: 헤더 JSON 오류: {exc}") from None
    if not isinstance(meta, dict):
        raise TermsSeedError(f"{name}: 헤더는 JSON 객체여야 합니다.")
    expected_keys = (
        _TERMS_LOCALIZED_META_KEYS
        if meta.get("format") == TERMS_FORMAT_LOCALIZED
        else _TERMS_META_KEYS
    )
    if set(meta) != set(expected_keys):
        raise TermsSeedError(f"{name}: 헤더 키는 정확히 {', '.join(expected_keys)} 여야 합니다.")
    if meta["format"] not in (TERMS_FORMAT, TERMS_FORMAT_LOCALIZED):
        raise TermsSeedError(
            f"{name}: 알 수 없는 형식 {meta['format']!r} "
            f"(기대: {TERMS_FORMAT} 또는 {TERMS_FORMAT_LOCALIZED})"
        )
    if meta["doc_key"] not in TERMS_DOC_KEYS:
        raise TermsSeedError(f"{name}: doc_key {meta['doc_key']!r} 는 허용 목록에 없습니다: {sorted(TERMS_DOC_KEYS)}")
    for field in ("version", "consent_version"):
        if not isinstance(meta[field], int) or isinstance(meta[field], bool) or meta[field] < 1:
            raise TermsSeedError(f"{name}: {field} 는 1 이상의 정수여야 합니다: {meta[field]!r}")
    if not isinstance(meta["title"], str) or not meta["title"].strip():
        raise TermsSeedError(f"{name}: title 이 비어 있습니다.")
    locale = str(meta.get("locale") or "ko-KR")
    jurisdiction = str(meta.get("jurisdiction") or "KR")
    if not locale.strip() or len(locale) > 20:
        raise TermsSeedError(f"{name}: locale 이 올바르지 않습니다: {locale!r}")
    if not jurisdiction.isupper() or not jurisdiction.isalpha() or len(jurisdiction) > 16:
        raise TermsSeedError(
            f"{name}: jurisdiction 이 올바르지 않습니다: {jurisdiction!r}"
        )
    if not isinstance(meta["is_required"], bool):
        raise TermsSeedError(f"{name}: is_required 는 true/false 여야 합니다.")
    try:
        effective_at = date.fromisoformat(meta["effective_at"])
        retired_at = date.fromisoformat(meta["retired_at"]) if meta["retired_at"] is not None else None
    except (TypeError, ValueError) as exc:
        raise TermsSeedError(f"{name}: 날짜는 YYYY-MM-DD 여야 합니다: {exc}") from None
    if not body.endswith("\n"):
        raise TermsSeedError(f"{name}: 파일은 개행 하나로 끝나야 합니다.")
    doc = TermsSeed(
        doc_key=meta["doc_key"],
        version=meta["version"],
        consent_version=meta["consent_version"],
        title=meta["title"],
        body=body[:-1],
        is_required=meta["is_required"],
        effective_at=effective_at,
        retired_at=retired_at,
        locale=locale,
        jurisdiction=jurisdiction,
    )
    if name != doc.filename:
        raise TermsSeedError(f"{name}: 파일명은 헤더대로 {doc.filename} 이어야 합니다.")
    return doc


def parse_terms_file(path: Path) -> TermsSeed:
    return parse_terms_text(path.read_bytes().decode("utf-8"), name=path.name)


def read_terms_dir(directory: Path) -> list[TermsSeed]:
    """디렉터리의 모든 약관 파일. 없거나 (doc_key, version) 이 겹치면 레포가 깨진 것이다."""
    if not directory.is_dir():
        raise TermsSeedError(f"약관 시드 디렉터리가 없습니다: {directory}")
    docs = [parse_terms_file(path) for path in sorted(directory.glob("*.md"))]
    seen: dict[tuple[str, int, str, str], str] = {}
    for doc in docs:
        if doc.key in seen:
            raise TermsSeedError(
                f"{doc.filename}: {seen[doc.key]} 와 같은 "
                "(doc_key, version, locale, jurisdiction) 입니다."
            )
        seen[doc.key] = doc.filename
    return docs


def _terms_table(conn) -> Table:
    if TERMS_TABLE not in inspect(conn).get_table_names():
        raise TermsSeedError(
            f"{TERMS_TABLE} 테이블이 없습니다. `uv run alembic upgrade head` 를 먼저 실행하세요."
        )
    return Table(TERMS_TABLE, MetaData(), autoload_with=conn)


def _describe_terms_diff(field: str, want: Any, have: Any) -> str:
    if field == "body":
        offset = next(
            (i for i, (a, b) in enumerate(zip(want, have)) if a != b),
            min(len(want), len(have)),
        )
        return f"body[파일 {len(want)}자 vs DB {len(have)}자, 첫 차이 offset {offset}]"
    return f"{field}[파일 {want!r} vs DB {have!r}]"


def load_terms(conn, docs: list[TermsSeed], *, dry_run: bool) -> tuple[int, int, int]:
    """문서 키·버전·지역 기준 추가 전용 적재. 반환: (추가, 확인, 노출 종료)."""
    table = _terms_table(conn)
    localized_schema = "locale" in table.c and "jurisdiction" in table.c
    if not localized_schema and any(
        doc.locale != "ko-KR" or doc.jurisdiction != "KR" for doc in docs
    ):
        raise TermsSeedError(
            "번역 약관을 적재하려면 먼저 terms localization 마이그레이션을 적용하세요."
        )
    existing = {
        (
            row["doc_key"],
            row["version"],
            row.get("locale") or "ko-KR",
            row.get("jurisdiction") or "KR",
        ): row
        for row in conn.execute(select(table)).mappings()
    }
    inserted = verified = retired = 0
    for doc in docs:
        label = f"{doc.doc_key} v{doc.version} {doc.locale}/{doc.jurisdiction}"
        row = existing.get(doc.key)
        if row is None:
            if not dry_run:
                values = {
                    "doc_key": doc.doc_key,
                    "version": doc.version,
                    "consent_version": doc.consent_version,
                    "title": doc.title,
                    "body": doc.body,
                    "is_required": doc.is_required,
                    "effective_at": doc.effective_at,
                    "retired_at": doc.retired_at,
                }
                if localized_schema:
                    values.update(
                        locale=doc.locale,
                        jurisdiction=doc.jurisdiction,
                    )
                conn.execute(table.insert().values(**values))
            inserted += 1
            print(f"  {label:<28} insert")
            continue

        diffs = [
            _describe_terms_diff(field, getattr(doc, field), row[field])
            for field in _TERMS_VERIFY_FIELDS
            if row[field] != getattr(doc, field)
        ]
        if diffs:
            raise TermsSeedError(
                f"{label} 가 DB에 다른 내용으로 있습니다 ({'; '.join(diffs)}). "
                "게시된 버전은 수정하지 않습니다 — 파일을 DB와 맞추거나 버전을 올린 새 파일을 만드세요."
            )
        if doc.retired_at == row["retired_at"]:
            verified += 1
            print(f"  {label:<28} verified")
        elif row["retired_at"] is None:
            if not dry_run:
                conn.execute(update(table).where(table.c.id == row["id"]).values(retired_at=doc.retired_at))
            retired += 1
            print(f"  {label:<28} retire→{doc.retired_at}")
        else:
            raise TermsSeedError(
                f"{label} 의 retired_at 이 다릅니다: 파일 {doc.retired_at} / DB {row['retired_at']}. "
                "노출 종료 기록은 되돌리지 않습니다 — 수동 확인이 필요합니다."
            )
    return inserted, verified, retired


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
    authored = [t for t in tables if t in AUTHORED_TABLES]
    if authored:
        print(
            f"✗ {', '.join(authored)} 은(는) authored 시드입니다 — 번들로 내보내지 않습니다. "
            f"{DEFAULT_TERMS_DIR}/ 의 파일을 편집하세요.",
            file=sys.stderr,
        )
        return 2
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


def validate_stage_bundle(bundle: dict) -> None:
    """구 stage/chapter 스냅샷을 일부만 적재하는 사고를 연결 전에 막는다."""
    tables = bundle["tables"]
    if "character_chapter" in tables or "character_stage_intro" in tables:
        raise ValueError("Legacy stage seed: migrate the legacy database to 062 and export again")
    stage_spec = tables.get("character_stage")
    if stage_spec is not None and "stage_uid" not in stage_spec["columns"]:
        raise ValueError("Stage seed requires stage_uid (062_stage_consolidation)")


def apply_dev_media_review(bundle: dict, *, app_env: str | None = None) -> dict:
    """dev 검수 제외·갤러리 1미디어 정책을 적재 직전 번들에 적용한다.

    같은 content.json을 prod에서도 사용하므로 파일 자체는 운영 스냅샷으로 남긴다.
    dev 가 아닌 환경에서는 입력을 전혀 바꾸지 않는다.
    """

    env = get_settings().app_env if app_env is None else app_env
    if env != "dev":
        return bundle

    tables = bundle["tables"]

    # 선택한 media/shorts를 참조하는 콘텐츠 행도 함께 제외한다. file_store,
    # media_tag, product_shorts처럼 종속 테이블이 늘어도 column 이름으로 따라간다.
    for spec in tables.values():
        columns = spec["columns"]
        if "media_id" in columns:
            index = columns.index("media_id")
            spec["rows"] = [
                row
                for row in spec["rows"]
                if row[index] not in DEV_MEDIA_REVIEW_REMOVED_MEDIA_IDS
            ]
        if "shorts_id" in columns:
            index = columns.index("shorts_id")
            spec["rows"] = [
                row
                for row in spec["rows"]
                if row[index] not in DEV_MEDIA_REVIEW_REMOVED_SHORTS_IDS
            ]

    media = tables["media"]
    media_id_index = media["columns"].index("id")
    media["rows"] = [
        row
        for row in media["rows"]
        if row[media_id_index] not in DEV_MEDIA_REVIEW_REMOVED_MEDIA_IDS
    ]

    shorts = tables["shorts"]
    shorts_id_index = shorts["columns"].index("id")
    shorts["rows"] = [
        row
        for row in shorts["rows"]
        if row[shorts_id_index] not in DEV_MEDIA_REVIEW_REMOVED_SHORTS_IDS
    ]

    gallery = tables["gallery"]
    gallery_id_index = gallery["columns"].index("id")
    gallery["rows"] = [
        row
        for row in gallery["rows"]
        if row[gallery_id_index] not in DEV_MEDIA_REVIEW_REMOVED_GALLERY_IDS
    ]
    gallery_by_id = {row[gallery_id_index]: row for row in gallery["rows"]}

    gallery_media = tables["gallery_media"]
    link_id_index = gallery_media["columns"].index("id")
    link_gallery_index = gallery_media["columns"].index("gallery_id")
    content_order_index = gallery_media["columns"].index("content_order")
    gallery_media["rows"] = [
        row
        for row in gallery_media["rows"]
        if row[link_gallery_index] not in DEV_MEDIA_REVIEW_REMOVED_GALLERY_IDS
    ]

    grouped: dict[int, list[list]] = {}
    for row in gallery_media["rows"]:
        grouped.setdefault(row[link_gallery_index], []).append(row)

    next_gallery_id = max(gallery_by_id)
    split_gallery_rows: list[list] = []
    for source_gallery_id in sorted(grouped):
        links = sorted(
            grouped[source_gallery_id],
            key=lambda row: (
                row[content_order_index] is not None,
                row[content_order_index] if row[content_order_index] is not None else 0,
                row[link_id_index],
            ),
        )
        links[0][content_order_index] = 0
        for link in links[1:]:
            next_gallery_id += 1
            new_gallery = list(gallery_by_id[source_gallery_id])
            new_gallery[gallery_id_index] = next_gallery_id
            split_gallery_rows.append(new_gallery)
            link[link_gallery_index] = next_gallery_id
            link[content_order_index] = 0

    gallery["rows"].extend(split_gallery_rows)

    # 번호를 매긴 뒤에 빼는 검수분. 미디어와 그 미디어에 매달린 행(게시물 연결·숏츠·
    # 파일·태그 등)을 걷고, 그 때문에 미디어가 하나도 안 남은 게시물과 사라진 숏츠를
    # 가리키던 행도 함께 걷는다.
    late = DEV_CONTENT_REVIEW_LATE_REMOVED_MEDIA_IDS
    link_media_index = gallery_media["columns"].index("media_id")
    emptied = {
        row[link_gallery_index] for row in gallery_media["rows"] if row[link_media_index] in late
    }
    shorts_media_index = shorts["columns"].index("media_id")
    late_shorts = {
        row[shorts_id_index] for row in shorts["rows"] if row[shorts_media_index] in late
    }
    for spec in tables.values():
        columns = spec["columns"]
        if "media_id" in columns:
            index = columns.index("media_id")
            spec["rows"] = [row for row in spec["rows"] if row[index] not in late]
        if "shorts_id" in columns:
            index = columns.index("shorts_id")
            spec["rows"] = [row for row in spec["rows"] if row[index] not in late_shorts]
    media["rows"] = [row for row in media["rows"] if row[media_id_index] not in late]
    still_linked = {row[link_gallery_index] for row in tables["gallery_media"]["rows"]}
    emptied -= still_linked
    gallery["rows"] = [row for row in gallery["rows"] if row[gallery_id_index] not in emptied]
    for spec in tables.values():
        columns = spec["columns"]
        if "gallery_id" in columns:
            index = columns.index("gallery_id")
            spec["rows"] = [row for row in spec["rows"] if row[index] not in emptied]

    gallery["rows"].sort(key=lambda row: row[gallery_id_index])
    tables["gallery_media"]["rows"].sort(key=lambda row: row[link_id_index])
    return bundle


def cmd_load(
    path: Path, *, replace: bool, dry_run: bool, terms_dir: Path = DEFAULT_TERMS_DIR
) -> int:
    bundle = _load_bundle(path)
    apply_dev_media_review(bundle)
    validate_stage_bundle(bundle)
    # 약관 파일은 DB 에 손대기 전에 먼저 읽는다 — 형식 오류는 트랜잭션 밖에서 잡힌다.
    terms_docs = read_terms_dir(terms_dir)

    names = bundle.get("table_order") or list(bundle["tables"])
    authored = [n for n in names if n in AUTHORED_TABLES]
    if authored:
        raise TermsSeedError(
            f"번들에 authored 테이블이 들어 있습니다: {', '.join(authored)}. "
            f"약관은 {terms_dir}/ 로만 넣습니다."
        )

    engine = _engine()
    conn = _connect_or_die(engine)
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
                    row = {c: _decode(raw[index[c]], db_cols[c]) for c in common}
                    payload.append(row)

                if payload and not dry_run:
                    for start in range(0, len(payload), 500):
                        conn.execute(table.insert(), payload[start : start + 500])
                    _reset_sequences(conn, table)

                inserted_total += len(payload)
                skipped_total += skipped
                note = f" (컬럼 {len(dropped)}개 무시: {', '.join(dropped)})" if dropped else ""
                print(f"  {table.name:<28} +{len(payload):<6} skip {skipped:<6}{note}")

            # authored 약관은 같은 트랜잭션에서 잇는다. 파일과 게시본이 어긋나면 사람이
            # 봐야 하는 드리프트라, 반쯤 시드된 DB 를 남기지 않고 전부 되돌린다.
            print(f"약관(authored): {terms_dir}")
            terms_inserted, terms_verified, terms_retired = load_terms(
                conn, terms_docs, dry_run=dry_run
            )

            if dry_run:
                conn.rollback()
                raise _Rollback()
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    print(
        f"✓ 적재 완료: {inserted_total} rows 삽입 · {skipped_total} rows 건너뜀 (이미 존재) · "
        f"약관 {terms_inserted} 추가 · {terms_verified} 확인 · {terms_retired} 노출 종료"
    )
    return 0


class _Rollback(Exception):
    """dry-run 에서 트랜잭션을 되돌리기 위한 신호."""


def cmd_info(path: Path, terms_dir: Path = DEFAULT_TERMS_DIR) -> int:
    bundle = _load_bundle(path)
    terms_docs = read_terms_dir(terms_dir)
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

        file_keys = {doc.key for doc in terms_docs}
        if TERMS_TABLE in present:
            table = Table(TERMS_TABLE, meta, autoload_with=engine)
            localized_schema = "locale" in table.c and "jurisdiction" in table.c
            columns = [table.c.doc_key, table.c.version]
            if localized_schema:
                columns.extend([table.c.locale, table.c.jurisdiction])
            db_keys = {
                (
                    row["doc_key"],
                    row["version"],
                    row.get("locale") or "ko-KR",
                    row.get("jurisdiction") or "KR",
                )
                for row in conn.execute(select(*columns)).mappings()
            }
            print(f"약관(authored): {terms_dir} 파일 {len(file_keys)} · DB {len(db_keys)}")
            only_file = sorted(file_keys - db_keys)
            only_db = sorted(db_keys - file_keys)
            if only_file:
                print(
                    "  DB에 없음(다음 load 가 넣음): "
                    + ", ".join(f"{k} v{v} {locale}/{region}" for k, v, locale, region in only_file)
                )
            if only_db:
                print(
                    "  파일에 없음(DB에만 있음): "
                    + ", ".join(f"{k} v{v} {locale}/{region}" for k, v, locale, region in only_db)
                )
        else:
            print(f"약관(authored): {terms_dir} 파일 {len(file_keys)} · DB (없음)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="seed", description=__doc__)
    parser.add_argument("--file", "--path", dest="path", help=f"시드 번들 경로(기본 {DEFAULT_PATH})")
    sub = parser.add_subparsers(dest="command", required=True)

    p_export = sub.add_parser("export", help="현재 DB의 콘텐츠 데이터를 번들로 저장")
    p_export.add_argument("--tables", help="쉼표로 구분한 테이블 목록(기본: 콘텐츠 테이블 전체)")

    p_load = sub.add_parser("load", help="번들과 약관을 DB에 적재(멱등)")
    p_load.add_argument("--replace", action="store_true", help="번들 테이블을 비우고 다시 채운다(약관 제외)")
    p_load.add_argument("--dry-run", action="store_true", help="쓰지 않고 결과만 출력")
    p_load.add_argument("--terms-dir", help=f"약관 파일 디렉터리(기본 {DEFAULT_TERMS_DIR})")

    p_info = sub.add_parser("info", help="번들·약관과 현재 DB 비교")
    p_info.add_argument("--terms-dir", help=f"약관 파일 디렉터리(기본 {DEFAULT_TERMS_DIR})")

    args = parser.parse_args(argv)
    path = Path(args.path) if args.path else DEFAULT_PATH

    if args.command == "export":
        tables = [t.strip() for t in args.tables.split(",") if t.strip()] if args.tables else SEED_TABLES
        stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        return cmd_export(path, tables, stamp)
    terms_dir = Path(args.terms_dir) if getattr(args, "terms_dir", None) else DEFAULT_TERMS_DIR
    try:
        if args.command == "load":
            try:
                return cmd_load(path, replace=args.replace, dry_run=args.dry_run, terms_dir=terms_dir)
            except _Rollback:
                print("✓ dry-run 완료: 변경 없음")
                return 0
        if args.command == "info":
            return cmd_info(path, terms_dir=terms_dir)
    except TermsSeedError as exc:
        print(f"✗ 약관 시드 불일치: {exc}", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
