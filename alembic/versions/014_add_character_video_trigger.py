"""split character_video.trigger into character_video_trigger table

Revision ID: 014_character_video_trigger
Revises: 013_character_video
Create Date: 2026-07-15

한 영상에 트리거가 여러 개일 수 있어 단일 컬럼을 1:N 테이블로 분리한다.
character_video.trigger 컬럼을 제거하고 character_video_trigger 테이블로 대체한다.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "014_character_video_trigger"
down_revision: Union[str, None] = "013_character_video"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "character_video_trigger",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("character_video_id", sa.BigInteger(), nullable=False),
        sa.Column("value", sa.String(length=100), nullable=False),
        sa.ForeignKeyConstraint(
            ["character_video_id"], ["character_video.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_character_video_trigger_character_video_id"),
        "character_video_trigger",
        ["character_video_id"],
        unique=False,
    )
    op.drop_column("character_video", "trigger")


def downgrade() -> None:
    op.add_column(
        "character_video",
        sa.Column("trigger", sa.String(length=100), nullable=True),
    )
    op.drop_index(
        op.f("ix_character_video_trigger_character_video_id"),
        table_name="character_video_trigger",
    )
    op.drop_table("character_video_trigger")
