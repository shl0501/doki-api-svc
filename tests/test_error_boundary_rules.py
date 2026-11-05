"""오류 → HTTP 응답은 전역 처리기 한 곳이다 — ADR-0035 X10 의 기계 검사.

세 가지를 센다.

1. 처리기 밖 `HTTPException(...)` 호출. 업무 실패는 `DomainError` 하위 예외로 던지고,
   HTTP 응답으로 바꾸는 것은 `app.services.observability.error_code` 의 처리기뿐이다.
2. `DomainError` 하위가 아닌 업무 예외 뿌리. `app/` 안에서 내장 예외(`Exception`·
   `ValueError` 등)만 상속하는 공개 클래스다. 이름이 `_` 로 시작하는 클래스는 모듈 안
   흐름 제어용이라 세지 않는다.
3. 라우트의 except → HTTP 변환. `app/api/` 안 except 블록이 새 예외를 던지거나 응답을
   돌려주는 자리다(스키마 검사기 `app/api/schemas/` 는 422 를 위한 ValueError 라 뺀다).

허용 목록은 「아직 고치지 않은 자리」다. 줄이기만 하고 늘리지 않는다.
"""

from __future__ import annotations

import ast
import builtins
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
HANDLER_MODULE = APP / "services" / "observability" / "error_code.py"

_BUILTIN_EXCEPTIONS = {
    name
    for name, value in vars(builtins).items()
    if isinstance(value, type) and issubclass(value, BaseException)
}


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _modules(base: Path):
    for path in sorted(base.rglob("*.py")):
        yield path, ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _call_name(node: ast.AST) -> str:
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def http_exception_calls() -> list[str]:
    found = []
    for path, tree in _modules(APP):
        if path == HANDLER_MODULE:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and _call_name(node) == "HTTPException":
                found.append(f"{_rel(path)}:{node.lineno}")
    return found


def non_domain_exception_roots() -> list[str]:
    found = []
    for path, tree in _modules(APP):
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef) or node.name.startswith("_"):
                continue
            if path == APP / "errors.py" and node.name == "DomainError":
                continue
            bases = [_call_name(base) for base in node.bases]
            if bases and all(base in _BUILTIN_EXCEPTIONS for base in bases):
                found.append(f"{_rel(path)}:{node.name}")
    return found


def _handler_converts(handler: ast.ExceptHandler) -> bool:
    stack: list[ast.AST] = list(handler.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(node, ast.Raise) and node.exc is not None:
            return True
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Call):
            if "Response" in _call_name(node.value) or "error" in _call_name(node.value).lower():
                return True
        stack.extend(ast.iter_child_nodes(node))
    return False


def route_except_conversions() -> list[str]:
    found = []
    schemas = APP / "api" / "schemas"
    for path, tree in _modules(APP / "api"):
        if schemas in path.parents:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ExceptHandler) and _handler_converts(node):
                found.append(f"{_rel(path)}:{node.lineno}")
    return found


# ── 허용 목록(아직 고치지 않은 자리) ───────────────────────────────
# 줄 번호는 바뀌므로 파일별 개수로 둔다.

HTTP_EXCEPTION_ALLOWED: dict[str, int] = {}
NON_DOMAIN_ROOTS_ALLOWED: set[str] = set()
ROUTE_EXCEPT_ALLOWED: dict[str, int] = {}

def _per_file(items: list[str]) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in items:
        out[item.rsplit(":", 1)[0]] = out.get(item.rsplit(":", 1)[0], 0) + 1
    return out


def test_http_exception_only_in_handler():
    actual = _per_file(http_exception_calls())
    assert actual == HTTP_EXCEPTION_ALLOWED, (
        "HTTPException 은 전역 처리기 밖에서 만들지 않는다 — DomainError 하위 예외를 던진다"
    )


def test_business_exceptions_derive_from_domain_error():
    actual = set(non_domain_exception_roots())
    assert actual == NON_DOMAIN_ROOTS_ALLOWED, (
        "업무 예외는 app.errors.DomainError 하위로 둔다(code·status_code)"
    )


def test_routes_do_not_convert_exceptions():
    actual = _per_file(route_except_conversions())
    assert actual == ROUTE_EXCEPT_ALLOWED, (
        "라우트는 except 로 예외를 HTTP 로 바꾸지 않는다 — 전역 처리기가 맡는다"
    )
