from __future__ import annotations

import json
import logging

from app.db.session import engine
from app.logging_config import OperationalFormatter, configure_logging


def test_operational_formatter_emits_structured_extra_without_content():
    formatter = OperationalFormatter("%(levelname)s | %(name)s | %(message)s")
    record = logging.LogRecord(
        name="app.api.routes.conversation_stream",
        level=logging.INFO,
        pathname=__file__,
        lineno=10,
        msg="chat stream admission",
        args=(),
        exc_info=None,
    )
    record.turn_id = "turn-1"
    record.member_id = 42
    record.character_id = 7
    record.run_id = "run-1"
    record.generation_job_id = "job-1"
    record.status = "pending"
    record.message = "must-not-appear"
    record.upstream_body = "must-not-appear-either"

    rendered = formatter.format(record)
    _, structured = rendered.rsplit(" | ", 1)
    fields = json.loads(structured)

    assert fields == {
        "character_id": 7,
        "generation_job_id": "job-1",
        "member_id": 42,
        "run_id": "run-1",
        "status": "pending",
        "turn_id": "turn-1",
    }
    assert "must-not-appear" not in rendered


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
