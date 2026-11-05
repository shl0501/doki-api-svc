"""쓰기 라우트마다 무엇이 지키는지를 정본 목록(`app/api/route_guards.py`)과 대조한다.

ADR-0035 X8: 무인증 쓰기는 목록으로 두고, 콜백·내부·관리 경로는 경로별 토큰·서명을 한
의존성으로 확인한다. 라우터 코드를 읽어 손으로 세지 않고, 앱이 실제로 서빙하는 라우트
표(`app.main` · `app.web_main`)를 순회해 의존성 트리에서 판정한다.

새 쓰기 라우트가 인증 의존성 없이 들어오면 여기서 실패한다. 정말 무인증이어야 하면
`app/api/route_guards.py` 에 넣고 ADR-0035 X8 을 함께 고친다.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from fastapi import Depends, FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts

from app.api import route_guards
from app.api.deps import get_optional_member_id

WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@dataclass(frozen=True)
class WriteRoute:
    method: str
    path: str
    dependencies: frozenset[Callable[..., object]]

    @property
    def key(self) -> tuple[str, str]:
        return (self.method, self.path)


def _calls(dependant: Dependant) -> set[Callable[..., object]]:
    found: set[Callable[..., object]] = set()
    for sub in dependant.dependencies:
        if sub.call is not None:
            found.add(sub.call)
        found |= _calls(sub)
    return found


def write_routes(routes: Iterable) -> list[WriteRoute]:
    """앱 라우트 표를 펼쳐(include_router 로 붙은 것 포함) 쓰기 라우트만 낸다.

    `iter_route_contexts` 는 include 단계에서 붙은 의존성까지 합친 유효 라우트를 준다.
    """
    out = []
    for context in iter_route_contexts(list(routes)):
        if not isinstance(context.original_route, APIRoute):
            continue
        calls = frozenset(_calls(context.dependant))
        for method in sorted(set(context.methods) & WRITE_METHODS):
            out.append(WriteRoute(method, context.path, calls))
    return out


def _guarded_by_member_or_admin(route: WriteRoute) -> bool:
    return bool(
        route.dependencies & set(route_guards.MEMBER_AUTH_DEPENDENCIES)
    ) or route_guards.ADMIN_GUARD in route.dependencies


def guard_violations(routes: Iterable) -> list[str]:
    """정본 목록과 어긋나는 라우트를 사람이 읽을 문장으로 낸다. 빈 목록이면 맞다."""
    problems: list[str] = []
    for route in write_routes(routes):
        if _guarded_by_member_or_admin(route):
            if route.key in route_guards.UNAUTHENTICATED_WRITES:
                problems.append(
                    f"{route.method} {route.path}: 인증 의존성이 붙었는데 무인증 쓰기 목록에 남아 있다"
                )
            continue
        guard = route_guards.CALLBACK_GUARDS.get(route.key) or route_guards.DEBUG_ONLY_WRITES.get(
            route.key
        )
        if guard is not None:
            if guard not in route.dependencies:
                problems.append(
                    f"{route.method} {route.path}: 확인 의존성 {guard.__name__} 이 붙어 있지 않다"
                )
            continue
        if route.key not in route_guards.UNAUTHENTICATED_WRITES:
            problems.append(
                f"{route.method} {route.path}: 인증 의존성이 없는 새 쓰기 라우트다 — 인증을 붙이거나 "
                "app/api/route_guards.py 목록에 넣고 ADR-0035 X8 을 함께 고칠 것"
            )
    return problems


def _served_routes() -> list:
    import app.main
    import app.web_main

    return [*app.main.app.routes, *app.web_main.app.routes]


# ── 실제 앱 ──────────────────────────────────────────────────────


def test_every_write_route_matches_the_guard_list():
    assert guard_violations(_served_routes()) == []


def test_unauthenticated_writes_equal_the_canonical_list():
    """목록의 줄이 실제로 서빙되는 무인증 쓰기인지 — 지운 라우트가 목록에 남지 않게."""
    served = {
        route.key
        for route in write_routes(_served_routes())
        if not _guarded_by_member_or_admin(route)
        and route.key not in route_guards.CALLBACK_GUARDS
        and route.key not in route_guards.DEBUG_ONLY_WRITES
    }
    assert served == set(route_guards.UNAUTHENTICATED_WRITES)
    assert len(served) == 8


def test_every_listed_callback_and_debug_route_is_served():
    served = {route.key for route in write_routes(_served_routes())}
    listed = set(route_guards.CALLBACK_GUARDS) | set(route_guards.DEBUG_ONLY_WRITES)
    assert listed - served == set()


def test_admin_paths_carry_the_admin_token():
    """`/admin/` 아래 쓰기는 회원 토큰이 아니라 관리자 토큰으로 지킨다."""
    for route in write_routes(_served_routes()):
        if "/admin/" in route.path:
            assert route_guards.ADMIN_GUARD in route.dependencies, route.key


# ── 테스트가 실제로 잡는지 ──────────────────────────────────────


def test_contract_catches_a_new_unauthenticated_write():
    probe = FastAPI()

    @probe.post("/api/v1/probe/unguarded")
    async def unguarded():
        return {}

    @probe.post("/api/v1/probe/optional")
    async def optional(member_id: int | None = Depends(get_optional_member_id)):
        return {}

    problems = guard_violations(probe.routes)
    assert len(problems) == 2
    assert any("POST /api/v1/probe/unguarded" in p for p in problems)
    # 선택 인증은 인증이 아니다.
    assert any("POST /api/v1/probe/optional" in p for p in problems)


def test_contract_catches_a_callback_that_lost_its_guard():
    probe = FastAPI()

    @probe.post("/api/v1/payments/portone/webhook")
    async def webhook_without_signature_check():
        return {}

    assert guard_violations(probe.routes) == [
        "POST /api/v1/payments/portone/webhook: 확인 의존성 verified_portone_webhook_body 이 붙어 있지 않다"
    ]


def test_contract_sees_dependencies_added_at_include_time():
    """include_router(dependencies=...) 로 붙인 인증도 인증으로 센다."""
    from fastapi import APIRouter

    inner = APIRouter()

    @inner.post("/api/v1/probe/included")
    async def included():
        return {}

    probe = FastAPI()
    probe.include_router(inner, dependencies=[Depends(route_guards.MEMBER_AUTH_DEPENDENCIES[0])])
    assert guard_violations(probe.routes) == []
