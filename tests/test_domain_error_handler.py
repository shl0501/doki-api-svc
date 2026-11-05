"""업무 예외 → HTTP 응답 한 곳(ADR-0035 X10)의 응답 꼴.

본문은 `{"code", "message", <extra>, "detail": <옛 detail>}` 이다. `detail` 은 옛 앱이 읽던
값을 그대로 둔다(문장이던 자리는 문장, 사전이던 자리는 사전).
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI

from app.config import get_settings
from app.errors import Conflict, DomainError, NotFound, Unauthorized
from app.services.observability.error_code import ERROR_CODE_HEADER, install_error_handlers


class _MemberGone(NotFound):
    code = "MEMBER_NOT_FOUND"
    default_message = "회원을 찾을 수 없습니다."


class _Short(DomainError):
    status_code = 402
    code = "INSUFFICIENT_CREDIT"


class _Locked(Conflict):
    code = "TURN_LOCKED"
    detail_form = "object"


def _app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/text")
    async def text():
        raise _MemberGone()

    @app.get("/object")
    async def obj():
        raise _Short("크레딧이 부족합니다.", extra={"required": 3, "available": 1})

    @app.get("/code-only")
    async def code_only():
        raise _Locked(headers={"Retry-After": "2"})

    @app.get("/unauthorized")
    async def unauthorized():
        raise Unauthorized("Authentication failed")

    @app.get("/legacy")
    async def legacy():
        raise _Locked(detail={"outcome": "rejected"})

    return app


async def _get(path: str) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=_app()), base_url="http://test"
    ) as client:
        return await client.get(path)


@pytest.fixture(autouse=True)
def _header_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "error_code_header_enabled", True)


async def test_text_detail_stays_a_sentence():
    res = await _get("/text")
    assert res.status_code == 404
    assert res.json() == {
        "code": "MEMBER_NOT_FOUND",
        "message": "회원을 찾을 수 없습니다.",
        "detail": "회원을 찾을 수 없습니다.",
    }
    assert res.headers[ERROR_CODE_HEADER] == "MEMBER_NOT_FOUND"


async def test_object_detail_keeps_code_message_and_extra():
    res = await _get("/object")
    assert res.status_code == 402
    assert res.json() == {
        "code": "INSUFFICIENT_CREDIT",
        "message": "크레딧이 부족합니다.",
        "required": 3,
        "available": 1,
        "detail": {
            "code": "INSUFFICIENT_CREDIT",
            "message": "크레딧이 부족합니다.",
            "required": 3,
            "available": 1,
        },
    }


async def test_code_only_detail_has_no_message_and_keeps_headers():
    res = await _get("/code-only")
    assert res.status_code == 409
    assert res.json()["detail"] == {"code": "TURN_LOCKED"}
    assert res.json()["code"] == "TURN_LOCKED"
    assert res.headers["Retry-After"] == "2"


async def test_401_gets_www_authenticate_from_the_handler():
    res = await _get("/unauthorized")
    assert res.status_code == 401
    assert res.headers["WWW-Authenticate"] == "Bearer"
    # iOS AuthAPI 가 이 문장을 비교한다.
    assert res.json()["detail"] == "Authentication failed"


async def test_irregular_legacy_detail_is_passed_through():
    res = await _get("/legacy")
    assert res.json()["detail"] == {"outcome": "rejected"}
    assert res.json()["code"] == "TURN_LOCKED"


async def test_framework_http_errors_get_a_code_too():
    res = await _get("/no-such-path")
    assert res.status_code == 404
    assert res.json() == {"code": "NOT_FOUND", "message": "Not Found", "detail": "Not Found"}
