"""인증 영속화 — member.email, member_social_auth 유니크

Revision ID: 010_auth_persistence
Revises: 009_erd_v2
Create Date: 2026-07-08

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "010_auth_persistence"
down_revision: Union[str, None] = "009_erd_v2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("member", sa.Column("email", sa.String(255), nullable=True))
    op.create_unique_constraint(
        "uq_social_auth_type_account",
        "member_social_auth",
        ["social_type", "social_account"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_social_auth_type_account", "member_social_auth", type_="unique")
    op.drop_column("member", "email")
