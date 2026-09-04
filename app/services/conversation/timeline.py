from datetime import datetime

from sqlalchemy import func
from sqlalchemy.sql.elements import ColumnElement

from app.models.chatting.chatting_history import ChattingHistory


def logical_time_sql() -> ColumnElement[datetime]:
    return func.coalesce(
        ChattingHistory.occurred_at,
        ChattingHistory.created_at,
    )


def logical_time(history: ChattingHistory) -> datetime:
    return history.occurred_at or history.created_at
