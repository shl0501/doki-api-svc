"""add character_action (user-triggered signature actions)

Revision ID: 020_character_action
Revises: 019_video_mood_from
Create Date: 2026-07-27

영상통화에서 유저가 버튼 클릭으로 발동하는 캐릭터 고유 행동(ADR-0013).
AI 선택용 character_video와 분리한다. 영상은 media/file_store 재사용.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "020_character_action"
down_revision: Union[str, None] = "019_video_mood_from"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "character_action",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column("media_id", sa.BigInteger(), nullable=False),
        sa.Column("label", sa.String(length=100), nullable=False),
        sa.Column("icon", sa.String(length=100), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=True),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["character_id"], ["character.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_character_action_character_id"),
        "character_action",
        ["character_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_character_action_media_id"),
        "character_action",
        ["media_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_character_action_media_id"), table_name="character_action")
    op.drop_index(
        op.f("ix_character_action_character_id"), table_name="character_action"
    )
    op.drop_table("character_action")
