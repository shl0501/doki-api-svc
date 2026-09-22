"""결제·본인확인 요청별 동의 문서 버전 증빙.

Revision ID: 090_action_consent
Revises: 089_member_content_locale
Create Date: 2026-09-22
"""

import sqlalchemy as sa
from alembic import op


revision = "090_action_consent"
down_revision = "089_member_content_locale"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "action_consent",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("request_id", sa.String(length=255), nullable=False),
        sa.Column("document_versions", sa.JSON(), nullable=False),
        sa.Column("locale", sa.String(length=20), server_default="ko-KR", nullable=False),
        sa.Column("jurisdiction", sa.String(length=16), server_default="KR", nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "action IN ('payment', 'subscription', 'identity_verification')",
            name="ck_action_consent_action",
        ),
        sa.CheckConstraint(
            "source IN ('ios', 'android', 'web')", name="ck_action_consent_source"
        ),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "member_id", "action", "request_id", name="uq_action_consent_request"
        ),
    )
    op.create_index(
        op.f("ix_action_consent_member_id"), "action_consent", ["member_id"], unique=False
    )
    op.create_index(
        op.f("ix_action_consent_occurred_at"), "action_consent", ["occurred_at"], unique=False
    )


def downgrade() -> None:
    # 동의 증빙은 롤백 때문에 삭제하면 안 된다. 구버전 앱은 이 표를 무시하면 된다.
    pass
