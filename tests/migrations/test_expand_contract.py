"""파괴적 마이그레이션은 선언 없이 들어오지 않는다 — expand/contract 가드.

배포는 migrate 잡이 먼저 돌고 그 뒤 서비스가 롤링으로 교체된다. 그 사이(수 분) 구이미지가 새
스키마 위에서 돈다. 그 창에서 구이미지를 깨뜨리거나 되돌릴 수 없는 변경은 "구이미지가 더는 기대지
않는다·지워도 된다"는 확인과 함께 별도 릴리스(contract 단계)로만 들어온다 — 그 확인을 파일 안에
`contract-step:` 한 줄로 남긴다.

    # contract-step: member.content_locale 은 137 이후 어떤 코드도 읽지 않는다(Stage B 게이트 뒤)

파괴적인 것:
- 스키마: drop_column·drop_table·rename_table, alter_column(이름·nullable=False·type_),
  기본값 없는 NOT NULL add_column
- 제약: drop_constraint(type_="check" 는 제외 — CHECK 를 푸는 것은 구이미지를 깨지 않는다),
  create_foreign_key(기존 FK 바꾸기 포함), create_unique_constraint,
  unique=True 인 create_index, 기존 테이블에 unique·FK 를 단 add_column
- 데이터: DELETE·TRUNCATE 원문 SQL, sa.delete / Table.delete()
- 위 것들의 원문 SQL(op.execute·bind.execute 안의 문자열)

보는 범위는 upgrade() 와 거기서 부르는 모듈 함수다. downgrade() 는 롤링 창에서 돌지 않으므로
보지 않는다(되돌리기의 drop·DELETE 에 선언을 요구하면 모든 추가 마이그레이션이 선언을 달게 된다).

기준선: 항목이 생긴 시점 이전 파일은 이미 적용됐으므로 보지 않는다 — 항목 묶음마다 기준선이 따로다.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"
# 스키마 항목(#241) 기준선 — 가드 도입(2026-10-31) 이전에 이미 적용된 리비전.
BASELINE_REVISION = 160
# 제약·데이터 항목(99-종합 §7-4 순번 6) 기준선 — 항목을 더한 2026-11-04 의 head.
CONSTRAINT_DATA_BASELINE = 181
MARKER = re.compile(r"contract-step:\s*\S")

SCHEMA = "schema"
CONSTRAINT_DATA = "constraint/data"

# 원문 SQL — 문자열 상수(f-string 의 고정 부분 포함)에서 찾는다
RAW_SQL = [
    (re.compile(r"\bDROP\s+(TABLE|COLUMN)\b", re.I), "raw DROP", SCHEMA),
    (re.compile(r"\bRENAME\s+(COLUMN|TO)\b", re.I), "raw RENAME", SCHEMA),
    (re.compile(r"\bALTER\s+COLUMN\b[^;]*\b(SET\s+NOT\s+NULL|TYPE|DROP\s+DEFAULT)\b", re.I), "raw ALTER COLUMN", SCHEMA),
    (re.compile(r"\bDROP\s+CONSTRAINT\b", re.I), "raw DROP CONSTRAINT", CONSTRAINT_DATA),
    (re.compile(r"\bADD\s+(CONSTRAINT\s+\S+\s+)?(FOREIGN\s+KEY|UNIQUE)\b", re.I), "raw ADD FOREIGN KEY/UNIQUE", CONSTRAINT_DATA),
    (re.compile(r"\bREFERENCES\b", re.I), "raw REFERENCES", CONSTRAINT_DATA),
    (re.compile(r"\bCREATE\s+UNIQUE\s+INDEX\b", re.I), "raw CREATE UNIQUE INDEX", CONSTRAINT_DATA),
    (re.compile(r"\bDELETE\s+FROM\b", re.I), "raw DELETE", CONSTRAINT_DATA),
    (re.compile(r"\bTRUNCATE\b", re.I), "raw TRUNCATE", CONSTRAINT_DATA),
]
# CREATE TABLE 안의 REFERENCES·UNIQUE 는 빈 새 테이블이라 파괴적이지 않다
CREATE_TABLE_SQL = re.compile(r"\bCREATE\s+TABLE\b", re.I)


def _is_true(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def _kw(call: ast.Call, name: str) -> ast.AST | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _call_name(call: ast.Call) -> str | None:
    """op.x(...)·batch_op.x(...)·별칭.x(...) 모두 x 로 본다 — 받는 쪽 이름에 기대지 않는다."""
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    if isinstance(call.func, ast.Name):  # from alembic.op import drop_column / from sqlalchemy import delete
        return call.func.id
    return None


def _column_adds_constraint(column: ast.AST) -> bool:
    if not isinstance(column, ast.Call):
        return False
    if _is_true(_kw(column, "unique")):
        return True
    return any(
        isinstance(n, ast.Call) and _call_name(n) == "ForeignKey" for n in ast.walk(column)
    )


# 대상 테이블 인자 자리 — (위치, 키워드). 같은 upgrade() 에서 만든 빈 테이블이면 제약은 파괴적이지 않다.
TABLE_ARG = {
    "add_column": (0, "table_name"),
    "create_index": (1, "table_name"),
    "create_unique_constraint": (1, "table_name"),
    "create_foreign_key": (1, "source_table"),
}


def _str_arg(call: ast.Call, position: int, keyword: str) -> str | None:
    node = call.args[position] if len(call.args) > position else _kw(call, keyword)
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _created_tables(nodes: list[ast.AST]) -> set[str]:
    return {
        table
        for node in nodes
        for n in ast.walk(node)
        if isinstance(n, ast.Call) and _call_name(n) == "create_table"
        and (table := _str_arg(n, 0, "table_name")) is not None
    }


def _call_hits(call: ast.Call, created: set[str] = frozenset()) -> list[tuple[str, str]]:
    name = _call_name(call)
    if name in TABLE_ARG and _str_arg(call, *TABLE_ARG[name]) in created:
        return []
    if name == "drop_column":
        return [("drop_column", SCHEMA)]
    if name == "drop_table":
        return [("drop_table", SCHEMA)]
    if name == "rename_table":
        return [("rename_table", SCHEMA)]
    if name == "alter_column":
        hits = []
        if _kw(call, "new_column_name") is not None:
            hits.append(("rename column", SCHEMA))
        nullable = _kw(call, "nullable")
        if isinstance(nullable, ast.Constant) and nullable.value is False:
            hits.append(("alter_column nullable=False", SCHEMA))
        if _kw(call, "type_") is not None:
            hits.append(("alter_column type_", SCHEMA))
        return hits
    if name == "add_column":
        hits = []
        columns = [a for a in call.args if isinstance(a, ast.Call)]
        for column in columns:
            nullable = _kw(column, "nullable")
            if (
                isinstance(nullable, ast.Constant)
                and nullable.value is False
                and _kw(column, "server_default") is None
            ):
                hits.append(("add_column nullable=False without server_default", SCHEMA))
            if _column_adds_constraint(column):
                hits.append(("add_column unique/FK", CONSTRAINT_DATA))
        return hits
    if name == "drop_constraint":
        kind = _kw(call, "type_")
        if isinstance(kind, ast.Constant) and kind.value == "check":  # CHECK 를 풀면 구이미지는 깨지지 않는다
            return []
        return [("drop_constraint", CONSTRAINT_DATA)]
    if name == "create_foreign_key":
        return [("create_foreign_key", CONSTRAINT_DATA)]
    if name == "create_unique_constraint":
        return [("create_unique_constraint", CONSTRAINT_DATA)]
    if name == "create_index" and _is_true(_kw(call, "unique")):
        return [("create_index unique=True", CONSTRAINT_DATA)]
    if name == "delete":  # sa.delete(t)·delete(t)·table.delete()
        return [("sa.delete", CONSTRAINT_DATA)]
    return []


def _strip_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        return body[1:]
    return body


def _upgrade_nodes(tree: ast.Module) -> list[ast.AST]:
    """upgrade() 와 거기서 (이름으로) 부르는 모듈 함수들, 그리고 그 안에서 이름으로 읽는 모듈 상수."""
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    constants: dict[str, ast.AST] = {}
    for n in tree.body:
        if isinstance(n, ast.Assign):
            for target in n.targets:
                if isinstance(target, ast.Name):
                    constants[target.id] = n.value
        elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.value is not None:
            constants[n.target.id] = n.value
    if "upgrade" not in functions:
        return []
    seen: set[str] = set()
    queue = ["upgrade"]
    nodes: list[ast.AST] = []
    used_names: set[str] = set()
    while queue:
        name = queue.pop()
        if name in seen:
            continue
        seen.add(name)
        for stmt in _strip_docstring(functions[name].body):
            nodes.append(stmt)
            for n in ast.walk(stmt):
                if isinstance(n, ast.Name):
                    used_names.add(n.id)
                    if n.id in functions and n.id not in seen:
                        queue.append(n.id)
    nodes.extend(constants[name] for name in sorted(used_names) if name in constants)
    return nodes


def _strings(node: ast.AST) -> list[str]:
    return [n.value for n in ast.walk(node) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


def destructive_hits_by_kind(source: str) -> list[tuple[str, str]]:
    tree = ast.parse(source)
    hits: list[tuple[str, str]] = []
    nodes = _upgrade_nodes(tree)
    created = _created_tables(nodes)
    for node in nodes:
        for n in ast.walk(node):
            if isinstance(n, ast.Call):
                hits.extend(_call_hits(n, created))
        for text in _strings(node):
            for pattern, label, kind in RAW_SQL:
                if kind == CONSTRAINT_DATA and label in {"raw REFERENCES", "raw ADD FOREIGN KEY/UNIQUE"} and CREATE_TABLE_SQL.search(text):
                    continue
                if pattern.search(text):
                    hits.append((label, kind))
    return list(dict.fromkeys(hits))


def destructive_hits(source: str) -> list[str]:
    return [label for label, _ in destructive_hits_by_kind(source)]


def _revision_number(path: Path) -> int | None:
    head = path.name.split("_", 1)[0]
    return int(head) if head.isdigit() else None


def _guarded_files() -> list[Path]:
    return sorted(
        p for p in VERSIONS.glob("*.py")
        if (n := _revision_number(p)) is not None and n > BASELINE_REVISION
    )


def violations(source: str, revision: int) -> list[str]:
    """선언이 없을 때 기준선 뒤 항목만 돌려준다."""
    if MARKER.search(source):
        return []
    baseline = {SCHEMA: BASELINE_REVISION, CONSTRAINT_DATA: CONSTRAINT_DATA_BASELINE}
    return [label for label, kind in destructive_hits_by_kind(source) if revision > baseline[kind]]


@pytest.mark.parametrize("path", _guarded_files(), ids=lambda p: p.name)
def test_destructive_migration_declares_contract_step(path: Path) -> None:
    source = path.read_text(encoding="utf-8")
    hits = violations(source, _revision_number(path))
    assert not hits, (
        f"{path.name}: 파괴적 변경({', '.join(hits)})인데 'contract-step:' 선언이 없다. "
        "롤링 창에서 구이미지가 그 컬럼·테이블·제약·행에 더는 기대지 않는다는 근거를 파일에 한 줄로 적거나, "
        "expand(추가·nullable·server_default·NOT VALID 등) 단계로 나눠 이번 릴리스에서는 빼라."
    )


def test_guard_sees_new_revisions() -> None:
    """기준선 번호가 현재 head 보다 뒤처지지 않았는지 — 가드가 빈 집합을 보고 있으면 의미가 없다."""
    numbers = [n for p in VERSIONS.glob("*.py") if (n := _revision_number(p)) is not None]
    assert max(numbers) >= CONSTRAINT_DATA_BASELINE >= BASELINE_REVISION


def _migration(body: str, *, marker: bool = False) -> str:
    head = "# contract-step: 구이미지는 이 제약·행에 기대지 않는다\n" if marker else ""
    return (
        head
        + "from alembic import op\nimport sqlalchemy as sa\n\n"
        + "def upgrade():\n"
        + "".join(f"    {line}\n" for line in body.splitlines())
        + "\ndef downgrade():\n    pass\n"
    )


def test_patterns_catch_the_known_shapes() -> None:
    assert destructive_hits(_migration('op.drop_column("member", "content_locale")')) == ["drop_column"]
    assert destructive_hits(
        _migration('op.add_column("t", sa.Column("x", sa.Text(), nullable=False))')
    ) == ["add_column nullable=False without server_default"]
    assert destructive_hits(
        _migration('op.add_column("t", sa.Column("x", sa.Text(), nullable=False, server_default="ko"))')
    ) == []
    assert destructive_hits(
        _migration('op.create_table("t", sa.Column("id", sa.Integer(), nullable=False, unique=True), '
                   'sa.Column("p", sa.Integer(), sa.ForeignKey("p.id")))')
    ) == []
    assert destructive_hits(_migration('op.execute("ALTER TABLE t ALTER COLUMN c SET NOT NULL")')) == ["raw ALTER COLUMN"]
    assert destructive_hits(_migration('"""drop table 은 설명일 뿐"""\nop.add_column("t", sa.Column("x", sa.Text()))')) == []


# 순번 6 항목마다: 선언 없는 가짜 마이그레이션은 실패, 선언 있는 것은 통과
CONSTRAINT_DATA_CASES = {
    "drop_constraint": 'op.drop_constraint("uq_t_x", "t", type_="unique")',
    "batch drop_constraint": 'with op.batch_alter_table("t") as batch_op:\n    batch_op.drop_constraint("fk_t_p", type_="foreignkey")',
    "create_foreign_key": 'op.create_foreign_key("fk_t_p", "t", "p", ["p_id"], ["id"])',
    "replace foreign key": 'op.drop_constraint("fk_t_p", "t", type_="foreignkey")\nop.create_foreign_key("fk_t_p", "t", "p", ["p_id"], ["id"], ondelete="RESTRICT")',
    "create_unique_constraint": 'op.create_unique_constraint("uq_t_x", "t", ["x"])',
    "create_index unique": 'op.create_index("ix_t_x", "t", ["x"], unique=True)',
    "add_column unique": 'op.add_column("t", sa.Column("x", sa.Text(), unique=True))',
    "add_column FK": 'op.add_column("t", sa.Column("p_id", sa.BigInteger(), sa.ForeignKey("p.id")))',
    "execute DELETE": 'op.execute("DELETE FROM t WHERE x IS NULL")',
    "bind text DELETE": 'op.get_bind().execute(sa.text("delete from t where id = :id"), {"id": 1})',
    "f-string DELETE": 'table = "t"\nop.execute(f"DELETE FROM {table}")',
    "module-constant DELETE": "op.execute(CLEANUP)",
    "helper DELETE": "_cleanup()",
    "TRUNCATE": 'op.execute("TRUNCATE t")',
    "sa.delete": 't = sa.table("t", sa.column("id"))\nop.execute(sa.delete(t).where(t.c.id == 1))',
    "Table.delete": 't = sa.table("t", sa.column("id"))\nop.execute(t.delete())',
    "raw DROP CONSTRAINT": 'op.execute("ALTER TABLE t DROP CONSTRAINT uq_t_x")',
    "raw ADD FOREIGN KEY": 'op.execute("ALTER TABLE t ADD CONSTRAINT fk_t_p FOREIGN KEY (p_id) REFERENCES p(id)")',
    "raw ADD UNIQUE": 'op.execute("ALTER TABLE t ADD CONSTRAINT uq_t_x UNIQUE (x)")',
    "raw CREATE UNIQUE INDEX": 'op.execute("CREATE UNIQUE INDEX ix_t_x ON t (x)")',
}
MODULE_EXTRAS = 'CLEANUP = "DELETE FROM t WHERE x IS NULL"\n\ndef _cleanup():\n    op.execute("DELETE FROM t")\n\n'
NEXT = CONSTRAINT_DATA_BASELINE + 1


@pytest.mark.parametrize("body", CONSTRAINT_DATA_CASES.values(), ids=CONSTRAINT_DATA_CASES.keys())
def test_constraint_and_data_changes_need_contract_step(body: str) -> None:
    assert violations(MODULE_EXTRAS + _migration(body), NEXT), "선언 없는 파괴적 변경을 놓쳤다"
    assert violations(MODULE_EXTRAS + _migration(body, marker=True), NEXT) == []


def test_constraint_and_data_items_skip_baseline_files() -> None:
    body = CONSTRAINT_DATA_CASES["drop_constraint"]
    assert violations(_migration(body), CONSTRAINT_DATA_BASELINE) == []
    assert violations(_migration(body), NEXT) == ["drop_constraint"]


@pytest.mark.parametrize(
    "body",
    [
        'op.create_index("ix_t_x", "t", ["x"])',
        'op.create_index("ix_t_x", "t", ["x"], unique=False)',
        'op.execute("UPDATE t SET x = 1")',
        'op.execute("CREATE TABLE t (id bigint PRIMARY KEY, p_id bigint REFERENCES p(id), x text UNIQUE)")',
        'op.create_check_constraint("ck_t_x", "t", "x > 0")',
        'op.drop_constraint("ck_t_x", "t", type_="check")\nop.create_check_constraint("ck_t_x", "t", "x IN (1, 2)")',
        'op.create_table("n", sa.Column("id", sa.Integer()), sa.Column("x", sa.Text()), sa.Column("p_id", sa.Integer()))\n'
        'op.create_index("ix_n_x", "n", ["x"], unique=True)\n'
        'op.create_unique_constraint("uq_n_x", "n", ["x"])\n'
        'op.create_foreign_key("fk_n_p", "n", "p", ["p_id"], ["id"])',
        'op.execute("INSERT INTO app_config (key, value) VALUES (\'k\', \'v\')")',
    ],
    ids=["plain index", "unique=False", "UPDATE", "CREATE TABLE refs", "check constraint", "widen check constraint", "new table constraints", "seed INSERT"],
)
def test_non_destructive_changes_pass(body: str) -> None:
    assert violations(_migration(body), NEXT) == []


def test_downgrade_is_not_scanned() -> None:
    source = (
        "from alembic import op\nimport sqlalchemy as sa\n\n"
        'def upgrade():\n    op.add_column("t", sa.Column("x", sa.Text()))\n\n'
        'def downgrade():\n    op.execute("DELETE FROM app_config WHERE key = \'k\'")\n'
        '    op.drop_constraint("uq_t_x", "t")\n    op.drop_column("t", "x")\n'
    )
    assert violations(source, NEXT) == []
