"""앱 안 피드백을 닫은 회원에게 며칠 뒤 다시, 최대 세 번만 묻는다.

왜: 1.0.43 은 창을 닫아도 앱을 다시 켜면 또 물어 귀찮게 한다(2026-10-24 대표 지시: 닫으면 며칠 뒤,
최대 세 번, 응답하면 그만). 기기를 바꿔도 이어지도록 횟수를 서버에 둔다.

- `member_feedback_prompt`: 회원마다 한 줄(닫은 횟수, 마지막으로 닫은 시각).
- `promo.feedback.retry_days`(3) · `promo.feedback.max_asks`(3).

운영자가 먼저 넣어 둔 값은 덮지 않는다. downgrade 는 표와 두 행을 지운다.

Revision ID: 152_feedback_ask_limit
Revises: 151_member_feedback
Create Date: 2026-10-24
"""

import sqlalchemy as sa
from alembic import op


revision = "152_feedback_ask_limit"
down_revision = "151_member_feedback"
branch_labels = None
depends_on = None


PUBLIC_KEYS = [
    (
        "promo.feedback.retry_days",
        "3",
        "앱 안 피드백 창을 닫은 회원에게 다시 묻기까지 기다리는 날 수",
    ),
    (
        "promo.feedback.max_asks",
        "3",
        "앱 안 피드백을 묻는 최대 횟수. 이만큼 닫으면 더 묻지 않는다",
    ),
]


def upgrade() -> None:
    op.create_table(
        "member_feedback_prompt",
        sa.Column(
            "member_id",
            sa.BigInteger(),
            sa.ForeignKey("member.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("dismissed", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_dismissed_at", sa.DateTime(timezone=True), nullable=True),
    )

    table = sa.table(
        "app_config",
        sa.column("key", sa.String),
        sa.column("value", sa.Text),
        sa.column("is_public", sa.Boolean),
        sa.column("description", sa.Text),
    )
    conn = op.get_bind()
    existing = {row[0] for row in conn.execute(sa.text("SELECT key FROM app_config"))}
    rows = [
        {"key": key, "value": value, "is_public": True, "description": description}
        for key, value, description in PUBLIC_KEYS
        if key not in existing
    ]
    if rows:
        op.bulk_insert(table, rows)


def downgrade() -> None:
    conn = op.get_bind()
    for key, _value, _description in PUBLIC_KEYS:
        conn.execute(sa.text("DELETE FROM app_config WHERE key = :key"), {"key": key})
    op.drop_table("member_feedback_prompt")
