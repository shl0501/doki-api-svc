import json
from types import SimpleNamespace
from unittest.mock import Mock

from pydantic import SecretStr
import pytest
from google.oauth2 import service_account

from app.services.member import push_send


@pytest.fixture(autouse=True)
def reset_credentials():
    push_send._credentials.cache_clear()
    yield
    push_send._credentials.cache_clear()


def configure(monkeypatch, raw, path=""):
    monkeypatch.setattr(push_send, "get_settings", lambda: SimpleNamespace(
        fcm_credentials_file=path, fcm_credentials_json=SecretStr(raw)))


def test_json_credentials_use_messaging_scope(monkeypatch):
    info = {"project_id": "test", "private_key": "private-marker"}
    configure(monkeypatch, json.dumps(info))
    create = Mock(return_value=object())
    monkeypatch.setattr(service_account.Credentials, "from_service_account_info", create)
    credentials, project = push_send._credentials()
    assert project == "test"
    assert credentials is create.return_value
    create.assert_called_once_with(info, scopes=[push_send.FCM_SCOPE])


@pytest.mark.parametrize("raw", ["private-marker-invalid-json", '{"project_id":"test","private_key":"private-marker"}'])
def test_bad_json_does_not_expose_credential(monkeypatch, raw):
    configure(monkeypatch, raw)
    with pytest.raises(RuntimeError, match="Invalid FCM_CREDENTIALS_JSON") as error:
        push_send._credentials()
    assert "private-marker" not in str(error.value)
    assert error.value.__suppress_context__


def test_two_sources_rejected(monkeypatch):
    configure(monkeypatch, "{}", "/tmp/key.json")
    with pytest.raises(RuntimeError, match="only one"):
        push_send._credentials()


def test_google_auth_http_transport_is_installed():
    from google.auth.transport.requests import Request
    assert Request() is not None
