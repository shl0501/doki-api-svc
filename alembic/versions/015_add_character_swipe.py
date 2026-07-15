"""add character_swipe table

Revision ID: 015_character_swipe
Revises: 014_character_video_trigger
Create Date: 2026-07-15

탐색(스와이프) 기록. (member, character) 조합당 1행 = seen.
action: 'defer'(다시 볼래요) | 'reject'(거부). 개인화 알고리즘·재노출 판단에 사용.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "015_character_swipe"
down_revision: Union[str, None] = "014_character_video_trigger"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "character_swipe",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["character_id"], ["character.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "member_id", "character_id", name="uq_character_swipe_member_character"
        ),
    )
    op.create_index(
        op.f("ix_character_swipe_member_id"), "character_swipe", ["member_id"], unique=False
    )
    op.create_index(
        op.f("ix_character_swipe_character_id"), "character_swipe", ["character_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_character_swipe_character_id"), table_name="character_swipe")
    op.drop_index(op.f("ix_character_swipe_member_id"), table_name="character_swipe")
    op.drop_table("character_swipe")
