"""head 스키마가 ORM 모델과 같은가 — 체인 끝 상태의 성질.

마이그레이션 한 단계의 시험은 그 단계만 올린다. 여기는 head 까지 한 번 올려 표의 칸·인덱스가
모델과 같은지 본다(065·070 시험이 head 까지 올려 하던 확인을 옮겨 왔다). 표를 더하려면 TABLES 에 넣는다.
"""

import pytest
from sqlalchemy import create_engine, inspect

from app.config import get_settings
from app.models.chatting.chat_run_finalization import ChatRunFinalization
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from tests.migrations.conftest import _upgrade

TABLES = [ChatRunFinalization.__table__, ChatStreamTurn.__table__]


@pytest.mark.parametrize("table", TABLES, ids=lambda table: table.name)
def test_head_columns_and_indexes_match_the_model(migration_db, table):
    _upgrade("head")
    engine = create_engine(get_settings().database_url_sync)
    try:
        actual = inspect(engine)
        assert {c["name"] for c in actual.get_columns(table.name)} == set(table.c.keys())
        assert {
            i["name"]
            for i in actual.get_indexes(table.name)
            if not i.get("duplicates_constraint")
        } == {i.name for i in table.indexes}
    finally:
        engine.dispose()
