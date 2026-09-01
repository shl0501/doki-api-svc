from __future__ import annotations

import json
import logging

from app.db.session import engine
from app.logging_config import OperationalFormatter, configure_logging


def _record(msg: str = "chat stream admission") -> logging.LogRecord:
    return logging.LogRecord(
        name="app.api.routes.conversation_stream",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg=msg,
        args=(),
        exc_info=None,
    )


def test_operational_formatter_emits_json_line_without_content():
    formatter = OperationalFormatter()
    record = _record()
    record.turn_id = "turn-1"
    record.member_id = 42
    record.character_id = 7
    record.run_id = "run-1"
    record.generation_job_id = "job-1"
    record.request_id = "req-1"
    record.status = "pending"
    record.message = "must-not-appear"
    record.upstream_body = "must-not-appear-either"

    rendered = formatter.format(record)
    fields = json.loads(rendered)

    # 전체 라인이 JSON 하나여야 Insights 가 필드를 자동 추출한다.
    assert fields["level"] == "INFO"
    assert fields["logger"] == "app.api.routes.conversation_stream"
    assert fields["message"] == "chat stream admission"
    # 허용목록 필드는 camelCase 로 나간다 — chat-svc/voice-svc 와 필드명 통일.
    assert fields["turnId"] == "turn-1"
    assert fields["memberId"] == 42
    assert fields["characterId"] == 7
    assert fields["runId"] == "run-1"
    assert fields["generationJobId"] == "job-1"
    assert fields["requestId"] == "req-1"
    assert fields["status"] == "pending"
    # 허용목록 밖은 무엇을 넘겨도 나가지 않는다.
    assert "must-not-appear" not in rendered


def test_operational_formatter_serializes_exceptions():
    formatter = OperationalFormatter()
    record = _record("boom")
    try:
        raise ValueError("broken pipe")
    except ValueError:
        import sys

        record.exc_info = sys.exc_info()

    fields = json.loads(formatter.format(record))

    assert fields["message"] == "boom"
    assert "ValueError: broken pipe" in fields["error"]


def test_configure_logging_installs_operational_formatter(monkeypatch):
    configured: dict[str, object] = {}

    def capture_basic_config(**kwargs):
        configured.update(kwargs)

    monkeypatch.setattr(logging, "basicConfig", capture_basic_config)

    configure_logging(debug=False)

    handlers = configured["handlers"]
    assert isinstance(handlers, list)
    assert len(handlers) == 1
    assert isinstance(handlers[0].formatter, OperationalFormatter)
    assert configured["level"] == logging.INFO
    assert configured["force"] is True


def test_database_engine_hides_bound_parameters_from_errors_and_logs():
    assert engine.sync_engine.hide_parameters is True
