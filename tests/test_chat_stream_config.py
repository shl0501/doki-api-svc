import pytest
from pydantic import ValidationError

from app.config import Settings
from app.services.chat_stream.types import ParsedSSEFrame, StreamTurnStatus


def test_chat_stream_environment_defaults():
    settings = Settings(_env_file=None)
    assert settings.chat_stream_enabled is False
    assert settings.chat_stream_recovery_timeout_seconds == 180.0
    assert settings.chat_stream_recovery_retry_seconds == 1.0
    assert settings.chat_stream_max_frame_bytes == 262_144
    assert settings.chat_stream_shutdown_grace_seconds == 5.0
    assert settings.chat_stream_max_concurrent_streams == 100
    assert settings.chat_stream_max_concurrent_recoveries == 20
    assert settings.chat_stream_http_max_connections == 120
    assert settings.chat_stream_http_max_keepalive_connections == 20


def test_stream_contract_types_are_stable():
    frame = ParsedSSEFrame(
        raw=b'id: 3\nevent: accepted\ndata: {"generationJobId":"g1"}\n\n',
        event="accepted",
        event_id=3,
        data={"generationJobId": "g1"},
    )
    assert frame.event_id == 3
    assert StreamTurnStatus.STREAMING.value == "streaming"


def test_chat_stream_environment_overrides(monkeypatch):
    overrides = {
        "CHAT_STREAM_ENABLED": "true",
        "CHAT_STREAM_RECOVERY_TIMEOUT_SECONDS": "240.5",
        "CHAT_STREAM_RECOVERY_RETRY_SECONDS": "2.5",
        "CHAT_STREAM_MAX_FRAME_BYTES": "131072",
        "CHAT_STREAM_SHUTDOWN_GRACE_SECONDS": "7.5",
        "CHAT_STREAM_MAX_CONCURRENT_STREAMS": "50",
        "CHAT_STREAM_MAX_CONCURRENT_RECOVERIES": "10",
        "CHAT_STREAM_HTTP_MAX_CONNECTIONS": "70",
        "CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS": "10",
    }
    for name, value in overrides.items():
        monkeypatch.setenv(name, value)

    settings = Settings(_env_file=None)

    assert settings.chat_stream_enabled is True
    assert settings.chat_stream_recovery_timeout_seconds == 240.5
    assert settings.chat_stream_recovery_retry_seconds == 2.5
    assert settings.chat_stream_max_frame_bytes == 131072
    assert settings.chat_stream_shutdown_grace_seconds == 7.5
    assert settings.chat_stream_max_concurrent_streams == 50
    assert settings.chat_stream_max_concurrent_recoveries == 10
    assert settings.chat_stream_http_max_connections == 70
    assert settings.chat_stream_http_max_keepalive_connections == 10


@pytest.mark.parametrize(
    "environment_name",
    [
        "CHAT_STREAM_RECOVERY_TIMEOUT_SECONDS",
        "CHAT_STREAM_RECOVERY_RETRY_SECONDS",
        "CHAT_STREAM_MAX_FRAME_BYTES",
        "CHAT_STREAM_SHUTDOWN_GRACE_SECONDS",
        "CHAT_STREAM_MAX_CONCURRENT_STREAMS",
        "CHAT_STREAM_MAX_CONCURRENT_RECOVERIES",
        "CHAT_STREAM_HTTP_MAX_CONNECTIONS",
        "CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS",
    ],
)
@pytest.mark.parametrize("invalid_value", ["0", "-1"])
def test_chat_stream_numeric_limits_must_be_positive(
    monkeypatch, environment_name, invalid_value
):
    monkeypatch.setenv(environment_name, invalid_value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_chat_stream_keepalive_connections_cannot_exceed_total(monkeypatch):
    monkeypatch.setenv("CHAT_STREAM_HTTP_MAX_CONNECTIONS", "10")
    monkeypatch.setenv("CHAT_STREAM_HTTP_MAX_KEEPALIVE_CONNECTIONS", "11")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_chat_stream_total_connections_cover_streams_and_recoveries(monkeypatch):
    monkeypatch.setenv("CHAT_STREAM_MAX_CONCURRENT_STREAMS", "100")
    monkeypatch.setenv("CHAT_STREAM_MAX_CONCURRENT_RECOVERIES", "20")
    monkeypatch.setenv("CHAT_STREAM_HTTP_MAX_CONNECTIONS", "119")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)
