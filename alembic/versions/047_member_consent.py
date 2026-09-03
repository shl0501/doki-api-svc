"""회원 약관·마케팅 동의 현재 상태와 변경 이력."""

import sqlalchemy as sa
from alembic import op

revision = "047_member_consent"
down_revision = "046_opening_audio"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "member_consent",
        sa.Column("id", sa.BigInteger(), autoincrement=True, primary_key=True),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("terms_version", sa.Integer(), nullable=True),
        sa.Column("required_terms_agreed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("marketing_opt_in", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("marketing_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_source", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("member_id", name="uq_member_consent_member_id"),
        sa.CheckConstraint(
            "terms_version IS NULL OR terms_version > 0",
            name="ck_member_consent_terms_version_positive",
        ),
        sa.CheckConstraint("last_source IN ('ios', 'web')", name="ck_member_consent_source"),
    )
    op.create_index("ix_member_consent_member_id", "member_consent", ["member_id"])

    op.create_table(
        "member_consent_history",
        sa.Column("id", sa.BigInteger(), autoincrement=True, primary_key=True),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("terms_version", sa.Integer(), nullable=True),
        sa.Column("marketing_opt_in", sa.Boolean(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "event_type IN ('terms_accepted', 'marketing_opted_in', 'marketing_opted_out')",
            name="ck_member_consent_history_event_type",
        ),
        sa.CheckConstraint(
            "terms_version IS NULL OR terms_version > 0",
            name="ck_member_consent_history_terms_version_positive",
        ),
        sa.CheckConstraint("source IN ('ios', 'web')", name="ck_member_consent_history_source"),
    )
    op.create_index(
        "ix_member_consent_history_member_id", "member_consent_history", ["member_id"]
    )
    op.create_index(
        "ix_member_consent_history_occurred_at", "member_consent_history", ["occurred_at"]
    )


def downgrade() -> None:
    # 동의 시각·버전·철회 이력은 법적 증빙이다. downgrade로 삭제하지 않는다.
    # 제거가 꼭 필요하면 보존·백업 범위를 확인한 별도 수동 절차를 사용한다.
    pass
