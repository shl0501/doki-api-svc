"""add character_clip / character_clip_slot / character_clip_trigger

Revision ID: 021_character_clip
Revises: 020_character_action
Create Date: 2026-07-27

캐릭터 영상을 '자산(무엇인가)'과 '배치(언제 트는가)'로 나눠 저장한다(ADR-0014).
character_clip이 자산 1편, character_clip_slot이 재생 역할이며 자산 1 : 배치 N이다.
파일은 기존 media/file_store를 그대로 재사용한다(ADR-0007).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "021_character_clip"
down_revision: Union[str, None] = "020_character_action"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "character_clip",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column("media_id", sa.BigInteger(), nullable=False),
        sa.Column("clip_key", sa.String(length=100), nullable=False),
        sa.Column(
            "generation", sa.String(length=20), server_default="v1", nullable=False
        ),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("mood", sa.String(length=20), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="draft", nullable=False),
        sa.Column("source", sa.String(length=30), nullable=True),
        sa.Column(
            "meta",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=True,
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
        sa.UniqueConstraint(
            "character_id", "clip_key", "generation", name="uq_character_clip_key_generation"
        ),
    )
    op.create_index(
        op.f("ix_character_clip_character_id"), "character_clip", ["character_id"], unique=False
    )
    op.create_index(
        op.f("ix_character_clip_media_id"), "character_clip", ["media_id"], unique=False
    )
    op.create_index(
        "ix_character_clip_character_status", "character_clip", ["character_id", "status"]
    )

    op.create_table(
        "character_clip_slot",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("clip_id", sa.BigInteger(), nullable=False),
        sa.Column("play_type", sa.String(length=20), nullable=False),
        sa.Column("mood_from", sa.String(length=20), nullable=True),
        sa.Column("label", sa.String(length=100), nullable=True),
        sa.Column("icon", sa.String(length=100), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.ForeignKeyConstraint(["clip_id"], ["character_clip.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("clip_id", "play_type", name="uq_character_clip_slot_play_type"),
    )
    op.create_index(
        op.f("ix_character_clip_slot_clip_id"), "character_clip_slot", ["clip_id"], unique=False
    )

    op.create_table(
        "character_clip_trigger",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("clip_id", sa.BigInteger(), nullable=False),
        sa.Column("value", sa.String(length=100), nullable=False),
        sa.ForeignKeyConstraint(["clip_id"], ["character_clip.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_character_clip_trigger_clip_id"),
        "character_clip_trigger",
        ["clip_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_character_clip_trigger_clip_id"), table_name="character_clip_trigger")
    op.drop_table("character_clip_trigger")
    op.drop_index(op.f("ix_character_clip_slot_clip_id"), table_name="character_clip_slot")
    op.drop_table("character_clip_slot")
    op.drop_index("ix_character_clip_character_status", table_name="character_clip")
    op.drop_index(op.f("ix_character_clip_media_id"), table_name="character_clip")
    op.drop_index(op.f("ix_character_clip_character_id"), table_name="character_clip")
    op.drop_table("character_clip")
