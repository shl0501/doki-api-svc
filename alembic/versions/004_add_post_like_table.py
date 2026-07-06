"""add post_like table

Revision ID: 004_post_like
Revises: 003_member_gallery
Create Date: 2026-06-23

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "004_post_like"
down_revision: Union[str, None] = "003_member_gallery"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "post_like",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("post_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["post_id"], ["post.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_post_like_member_id"), "post_like", ["member_id"], unique=False)
    op.create_index(op.f("ix_post_like_post_id"), "post_like", ["post_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_post_like_post_id"), table_name="post_like")
    op.drop_index(op.f("ix_post_like_member_id"), table_name="post_like")
    op.drop_table("post_like")
