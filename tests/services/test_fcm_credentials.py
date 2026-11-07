import json
from types import SimpleNamespace
from unittest.mock import Mock

from pydantic import SecretStr
import pytest
from google.oauth2 import service_account

from app.services.member import push_send


def configure(raw, path=""):
    return SimpleNamespace(fcm_credentials_file=path, fcm_credentials_json=SecretStr(raw))


def test_json_credentials_use_messaging_scope(monkeypatch):
    info = {"project_id": "test", "private_key": "private-marker"}
    settings = configure(json.dumps(info))
    create = Mock(return_value=object())
    monkeypatch.setattr(service_account.Credentials, "from_service_account_info", create)
    credentials, project = push_send.load_credentials(settings)
    assert project == "test"
    assert credentials is create.return_value
    create.assert_called_once_with(info, scopes=[push_send.FCM_SCOPE])


@pytest.mark.parametrize("raw", ["private-marker-invalid-json", '{"project_id":"test","private_key":"private-marker"}'])
def test_bad_json_does_not_expose_credential(monkeypatch, raw):
    with pytest.raises(RuntimeError, match="Invalid FCM_CREDENTIALS_JSON") as error:
        push_send.load_credentials(configure(raw))
    assert "private-marker" not in str(error.value)
    assert error.value.__suppress_context__


def test_two_sources_rejected():
    with pytest.raises(RuntimeError, match="only one"):
        push_send.load_credentials(configure("{}", "/tmp/key.json"))


def test_google_auth_http_transport_is_installed():
    from google.auth.transport.requests import Request
    assert Request() is not None
