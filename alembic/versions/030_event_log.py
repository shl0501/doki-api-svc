"""사용자 활동 기록 표.

채팅·통화·요청이 어디에도 안 남아 있었다. 대화 내용은 `chatting_history` 에
있지만 "언제 얼마나 걸렸는지·어떤 모델이 답했는지·왜 그 영상을 골랐는지"는
로그 줄로만 흘러가 컨테이너를 재시작하면 사라졌다.

Revision ID: 030_event_log
Revises: 029_call_enabled
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "030_event_log"
down_revision = "029_call_enabled"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "event_log",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=True),
        sa.Column("character_id", sa.BigInteger(), nullable=True),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_event_log_at", "event_log", ["at"])
    op.create_index("ix_event_log_member_at", "event_log", ["member_id", "at"])
    op.create_index("ix_event_log_kind_at", "event_log", ["kind", "at"])


def downgrade() -> None:
    op.drop_index("ix_event_log_kind_at", table_name="event_log")
    op.drop_index("ix_event_log_member_at", table_name="event_log")
    op.drop_index("ix_event_log_at", table_name="event_log")
    op.drop_table("event_log")
