"""member 프로필 — 가입 직후 받는 닉네임·생년월일·성별. created_at 도 이제서야 단다."""

import sqlalchemy as sa
from alembic import op

revision = "042_member_profile"
down_revision = "041_moderation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("member", sa.Column("birth_date", sa.Date(), nullable=True))
    op.add_column("member", sa.Column("gender", sa.String(10), nullable=True))
    # 기존 행은 지금 시각으로 백필된다 — 정확하진 않지만 없는 것보다 낫다.
    op.add_column(
        "member",
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("member", "created_at")
    op.drop_column("member", "gender")
    op.drop_column("member", "birth_date")
