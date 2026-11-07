from types import SimpleNamespace

import pytest
from app.services.auth.errors import AuthFailed

from app.services.auth import kakao_auth


class _NoNetwork:
    async def post(self, *_args, **_kwargs):
        raise AssertionError("설정이 없으면 카카오를 부르기 전에 거절해야 한다")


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
            kakao_allowed_redirect_uri_set=frozenset(),
            debug=False,
        ),
    )

    token = await kakao_auth.exchange_kakao_authorization_code(
        "authorization-code",
        "https://dev.dokilabs.com/login",
        Client(),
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
        lambda: SimpleNamespace(
            kakao_rest_api_key="",
            kakao_client_secret="",
            kakao_allowed_redirect_uri_set=frozenset(),
            debug=False,
        ),
    )

    with pytest.raises(AuthFailed) as caught:
        await kakao_auth.exchange_kakao_authorization_code(
            "authorization-code",
            "https://dev.dokilabs.com/login",
            _NoNetwork(),
        )

    assert caught.value.status_code == 401
    assert caught.value.detail == kakao_auth.AUTH_FAILED_MESSAGE


@pytest.mark.parametrize(
    ("error_code", "expected_message"),
    [
        ("KOE320", kakao_auth.KAKAO_CODE_EXPIRED_MESSAGE),
        ("KOE101", kakao_auth.KAKAO_CONFIGURATION_MESSAGE),
        ("KOE999", f"{kakao_auth.KAKAO_TOKEN_FAILURE_MESSAGE} (KOE999)"),
    ],
)
async def test_exchange_kakao_code_exposes_only_safe_error_category(
    monkeypatch,
    error_code,
    expected_message,
):
    class Response:
        status_code = 400

        @staticmethod
        def json():
            return {
                "error": "invalid_grant",
                "error_code": error_code,
                "error_description": "contains-sensitive-authorization-code",
            }

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr(
        kakao_auth,
        "get_settings",
        lambda: SimpleNamespace(
            kakao_rest_api_key="rest-key",
            kakao_client_secret="client-secret",
            kakao_allowed_redirect_uri_set=frozenset(),
            debug=False,
        ),
    )

    with pytest.raises(AuthFailed) as caught:
        await kakao_auth.exchange_kakao_authorization_code(
            "authorization-code",
            "https://dev.dokilabs.com/login",
            Client(),
        )

    assert caught.value.status_code == 401
    assert caught.value.detail == expected_message
    assert "contains-sensitive" not in caught.value.detail


async def test_verify_kakao_token_exposes_only_profile_failure_stage(monkeypatch):
    class Response:
        status_code = 403

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, *_args, **_kwargs):
            return Response()

    monkeypatch.setattr(
        kakao_auth,
        "get_settings",
        lambda: SimpleNamespace(debug=False),
    )

    with pytest.raises(AuthFailed) as caught:
        await kakao_auth.verify_kakao_access_token("issued-access-token", Client())

    assert caught.value.status_code == 401
    assert caught.value.detail == f"{kakao_auth.KAKAO_PROFILE_FAILURE_MESSAGE} (HTTP 403)"
