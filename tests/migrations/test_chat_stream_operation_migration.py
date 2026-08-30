from pathlib import Path
from runpy import run_path

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE_REVISION = "036_chat_stream_attempt"
OPERATION_REVISION = "037_chat_stream_operation"
MIGRATION_PATH = (
    Path(__file__).parents[2]
    / "alembic/versions/037_chat_stream_operation.py"
)


def test_operation_migration_is_the_single_expected_successor():
    migration = run_path(str(MIGRATION_PATH))

    assert migration["revision"] == OPERATION_REVISION
    assert migration["down_revision"] == BASE_REVISION


def test_operation_kind_orm_contract():
    from app.models.chatting.chat_stream_turn import ChatStreamTurn
    from app.services.chat_stream.types import OpeningSource, StreamOperationKind

    assert list(StreamOperationKind) == [
        StreamOperationKind.MESSAGE,
        StreamOperationKind.OPENING,
    ]
    assert list(OpeningSource) == [
        OpeningSource.GENERATED,
        OpeningSource.FALLBACK,
        OpeningSource.PINNED,
    ]
    column = ChatStreamTurn.__table__.c.operation_kind
    assert column.type.length == 16
    assert column.nullable is False
    assert column.default.arg is StreamOperationKind.MESSAGE
    assert column.server_default.arg is StreamOperationKind.MESSAGE


def test_operation_migration_upgrade_and_downgrade(migration_db):
    _upgrade(BASE_REVISION)
    _upgrade(OPERATION_REVISION)

    assert _rows(
        migration_db,
        "SELECT column_name, is_nullable, character_maximum_length, column_default "
        "FROM information_schema.columns WHERE table_name = 'chat_stream_turn' "
        "AND column_name = 'operation_kind'",
    ) == [
        {
            "column_name": "operation_kind",
            "is_nullable": "NO",
            "character_maximum_length": 16,
            "column_default": "'message'::character varying",
        }
    ]
    assert _rows(
        migration_db,
        "SELECT conname FROM pg_constraint "
        "WHERE conrelid = 'chat_stream_turn'::regclass "
        "AND conname = 'ck_chat_stream_turn_operation_kind'",
    ) == [{"conname": "ck_chat_stream_turn_operation_kind"}]
    assert _rows(
        migration_db,
        "SELECT indexname FROM pg_indexes WHERE tablename = 'chat_stream_turn' "
        "AND indexname = 'ix_chat_stream_turn_run_operation_status'",
    ) == [{"indexname": "ix_chat_stream_turn_run_operation_status"}]

    _downgrade(BASE_REVISION)
    assert _rows(
        migration_db,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'chat_stream_turn' AND column_name = 'operation_kind'",
    ) == []
