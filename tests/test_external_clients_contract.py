"""외부 클라이언트는 진입점이 만들어 주입한다 (ADR-0035 X3).

세 가지를 센다.

- 만듦: 외부 클라이언트 생성자(`httpx.AsyncClient(`·`boto3.client(`·`PyJWKClient(` 등)는
  `app/clients.py` 에서만 부른다. 진입점(앱 lifespan·워커 main·운영 CLI)은 그 모듈의
  `open_clients` 를 부른다.
- 전역: 모듈 전역에 클라이언트를 붙들지 않는다 — `lru_cache` 로 감싼 클라이언트 공장,
  모듈 수준 클라이언트·전송·자격증명 변수.
- 시한: 고정 시한은 클라이언트를 만들 때 싣는다. 호출 자리의 `timeout=` 은 남은 예산으로
  줄이는 값(변수)만 허용하고, 숫자·상수·설정값(`*_timeout_seconds`)을 직접 넘기면 걸린다.

허용 목록은 줄어들기만 한다. 목록에 있는데 더는 걸리지 않는 자리도 실패로 본다 — 고친 뒤
목록에서 지우게 하려는 것이다.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
FACTORY = "app/clients.py"

CONSTRUCTORS = {
    "httpx.AsyncClient",
    "httpx.Client",
    "httpx.AsyncHTTPTransport",
    "httpx.HTTPTransport",
    "AsyncOpenAI",
    "OpenAI",
    "openai.AsyncOpenAI",
    "openai.OpenAI",
    "boto3.client",
    "boto3.resource",
    "PyJWKClient",
    "jwt.PyJWKClient",
}
CACHE_DECORATORS = {"lru_cache", "cache", "functools.lru_cache", "functools.cache"}
CLIENTISH = re.compile(
    r"(^|_)(client|clients|transport|verifier|credentials|jwks|token_sources?|http|sender)(_|$)",
    re.IGNORECASE,
)
# 외부 요청의 시한이 아니다 — 기다림의 상한, DB 세션 정리.
TIMEOUT_EXEMPT_CALLS = {
    "asyncio.wait_for",
    "asyncio.timeout",
    "wait_for",
    "timeout",
    "session_cleanup.close_session",
}
FIXED_TIMEOUT_ATTR = re.compile(r"timeout(_seconds|_s)?$", re.IGNORECASE)

# (경로, 종류) → 지금 걸리는 수. 같은 PR 안에서 0 으로 줄인다.
ALLOWED: dict[tuple[str, str], int] = {
}


def _dotted(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Call):
        return _dotted(node.func)
    return None


def _is_cache_decorator(node: ast.AST) -> bool:
    target = node.func if isinstance(node, ast.Call) else node
    return _dotted(target) in CACHE_DECORATORS


def _is_fixed_timeout(value: ast.AST) -> bool:
    if isinstance(value, ast.Constant) and isinstance(value.value, (int, float)):
        return value.value is not None
    if isinstance(value, ast.Name):
        return value.id.isupper()
    if isinstance(value, ast.Attribute):
        return bool(FIXED_TIMEOUT_ATTR.search(value.attr))
    return False


def _module_level_client(stmt: ast.stmt) -> list[str]:
    if isinstance(stmt, ast.Assign):
        targets = [t for t in stmt.targets if isinstance(t, ast.Name)]
        value = stmt.value
    elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
        targets = [stmt.target]
        value = stmt.value
    else:
        return []
    if isinstance(value, ast.Call) and _dotted(value.func) in {"ContextVar", "contextvars.ContextVar"}:
        return []
    return [t.id for t in targets if CLIENTISH.search(t.id) and not t.id.isupper()]


def scan(path: Path) -> Counter:
    rel = path.relative_to(ROOT).as_posix()
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
    found: Counter = Counter()
    for stmt in tree.body:
        for _ in _module_level_client(stmt):
            found[(rel, "전역")] += 1
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(_is_cache_decorator(d) for d in node.decorator_list) and CLIENTISH.search(node.name):
                found[(rel, "전역")] += 1
            for inner in ast.walk(node):
                if isinstance(inner, ast.Global) and any(CLIENTISH.search(n) for n in inner.names):
                    found[(rel, "전역")] += 1
        if isinstance(node, ast.Call) and rel != FACTORY and _dotted(node.func) in CONSTRUCTORS:
            found[(rel, "만듦")] += 1
    if rel != FACTORY:
        found[(rel, "시한")] += _fixed_timeouts(tree)
    return found


def _fixed_timeouts(tree: ast.Module) -> int:
    """호출 자리의 고정 시한. 함수 안에서 고정값을 담은 지역 변수를 넘겨도 센다."""
    count = 0
    scopes = [tree] + [
        n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    seen: set[int] = set()
    for scope in reversed(scopes):  # 안쪽 함수부터 — 호출 하나를 한 번만 센다
        fixed_names = {
            t.id
            for n in ast.walk(scope)
            if isinstance(n, ast.Assign) and _is_fixed_timeout(n.value)
            for t in n.targets
            if isinstance(t, ast.Name)
        }
        for node in ast.walk(scope):
            if not isinstance(node, ast.Call) or id(node) in seen:
                continue
            seen.add(id(node))
            if _dotted(node.func) in TIMEOUT_EXEMPT_CALLS:
                continue
            for kw in node.keywords:
                if kw.arg != "timeout":
                    continue
                value = kw.value
                if _is_fixed_timeout(value) or (
                    isinstance(value, ast.Name) and value.id in fixed_names
                ):
                    count += 1
    return count


def current() -> Counter:
    total: Counter = Counter()
    for path in sorted(APP.rglob("*.py")):
        total.update(scan(path))
    return total


def test_external_clients_are_built_only_by_the_entry_point() -> None:
    found = current()
    new = {k: v for k, v in found.items() if v > ALLOWED.get(k, 0)}
    stale = {k: v for k, v in ALLOWED.items() if found.get(k, 0) < v}
    assert not new, (
        "진입점 밖에서 외부 클라이언트를 만들거나 전역에 두거나 호출 자리에 고정 시한을 넘긴다"
        f"(ADR-0035 X3). app/clients.py 에서 만들어 주입하라: {sorted(new.items())}"
    )
    assert not stale, f"고친 자리는 허용 목록에서 지운다: {sorted(stale.items())}"


def test_scan_catches_each_kind(tmp_path: Path) -> None:
    sample = APP / "_x3_scan_sample.py"
    sample.write_text(
        "import httpx\nfrom functools import lru_cache\n"
        "_transport = None\n"
        "@lru_cache\ndef _client():\n    return httpx.AsyncClient(timeout=3)\n"
        "async def call(c, remaining):\n"
        "    await c.get('/', timeout=remaining)\n"
        "    await c.get('/', timeout=settings.chat_svc_timeout_seconds)\n",
        encoding="utf-8",
    )
    try:
        got = scan(sample)
    finally:
        sample.unlink()
    rel = "app/_x3_scan_sample.py"
    # 시한 2: 생성자의 timeout=3 과 설정값. 남은 예산(remaining)은 걸리지 않는다.
    assert got == Counter({(rel, "전역"): 2, (rel, "만듦"): 1, (rel, "시한"): 2})
