from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services.auth import kakao_auth


async def test_exchange_kakao_code_sends_server_credentials(monkeypatch):
    captured = {}

    class Response:
        status_code = 200

        @staticmethod
        def json():
            return {"access_token": "issued-access-token"}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, *, headers, data):
            captured.update(url=url, headers=headers, data=data)
            return Response()

    monkeypatch.setattr(
        kakao_auth,
        "get_settings",
        lambda: SimpleNamespace(
            kakao_rest_api_key="rest-key",
            kakao_client_secret="client-secret",
            debug=False,
        ),
    )
    monkeypatch.setattr(kakao_auth.httpx, "AsyncClient", lambda **_kwargs: Client())

    token = await kakao_auth.exchange_kakao_authorization_code(
        "authorization-code",
        "https://dev.dokilabs.com/login",
    )

    assert token == "issued-access-token"
    assert captured["url"] == kakao_auth.KAKAO_TOKEN_URL
    assert captured["data"] == {
        "grant_type": "authorization_code",
        "client_id": "rest-key",
        "client_secret": "client-secret",
        "redirect_uri": "https://dev.dokilabs.com/login",
        "code": "authorization-code",
    }


async def test_exchange_kakao_code_rejects_missing_rest_key(monkeypatch):
    monkeypatch.setattr(
        kakao_auth,
        "get_settings",
        lambda: SimpleNamespace(kakao_rest_api_key="", kakao_client_secret="", debug=False),
    )

    with pytest.raises(HTTPException) as caught:
        await kakao_auth.exchange_kakao_authorization_code(
            "authorization-code",
            "https://dev.dokilabs.com/login",
        )

    assert caught.value.status_code == 401
    assert caught.value.detail == kakao_auth.AUTH_FAILED_MESSAGE
