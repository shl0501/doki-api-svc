"""add media and character tables

Revision ID: 001_media_character
Revises:
Create Date: 2026-06-23

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "001_media_character"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "voice",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "media",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("media_type", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=50), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "character",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("voice_id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("total_follower", sa.Integer(), nullable=True),
        sa.Column("introduce", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["voice_id"], ["voice.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_character_voice_id"), "character", ["voice_id"], unique=False)
    op.create_table(
        "file_store",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("media_id", sa.BigInteger(), nullable=False),
        sa.Column("variant_type", sa.String(length=100), nullable=True),
        sa.Column("key", sa.String(length=512), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("size_byte", sa.BigInteger(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("length", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_file_store_media_id"), "file_store", ["media_id"], unique=False)
    op.create_table(
        "character_media",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column("media_id", sa.BigInteger(), nullable=False),
        sa.Column("usage_type", sa.String(length=100), nullable=False),
        sa.Column("content_order", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["character_id"], ["character.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_character_media_character_id"), "character_media", ["character_id"], unique=False
    )
    op.create_index(
        op.f("ix_character_media_media_id"), "character_media", ["media_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_character_media_media_id"), table_name="character_media")
    op.drop_index(op.f("ix_character_media_character_id"), table_name="character_media")
    op.drop_table("character_media")
    op.drop_index(op.f("ix_file_store_media_id"), table_name="file_store")
    op.drop_table("file_store")
    op.drop_index(op.f("ix_character_voice_id"), table_name="character")
    op.drop_table("character")
    op.drop_table("media")
    op.drop_table("voice")
