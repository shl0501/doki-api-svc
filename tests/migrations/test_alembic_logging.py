import logging

from tests.migrations.conftest import _upgrade


def test_alembic_upgrade_keeps_existing_loggers_enabled(migration_db):  # noqa: ARG001
    logger = logging.getLogger("dokilabs.migration-order")
    logger.disabled = False

    _upgrade("036_chat_stream_attempt")

    assert logger.disabled is False
