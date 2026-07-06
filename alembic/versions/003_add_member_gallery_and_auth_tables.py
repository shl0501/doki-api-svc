"""add member gallery and auth tables

Revision ID: 003_member_gallery
Revises: 002_post
Create Date: 2026-06-23

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "003_member_gallery"
down_revision: Union[str, None] = "002_post"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "member",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("nickname", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "member_auth",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.String(length=255), nullable=True),
        sa.Column("password", sa.String(length=255), nullable=False),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("member_id", name="uq_member_auth_member_id"),
    )
    op.create_index(op.f("ix_member_auth_member_id"), "member_auth", ["member_id"], unique=False)
    op.create_table(
        "member_social_auth",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("social_account", sa.String(length=255), nullable=True),
        sa.Column("social_type", sa.String(length=50), nullable=False),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_member_social_auth_member_id"), "member_social_auth", ["member_id"], unique=False
    )
    op.create_table(
        "character_follow",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["character_id"], ["character.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_character_follow_character_id"), "character_follow", ["character_id"], unique=False
    )
    op.create_index(
        op.f("ix_character_follow_member_id"), "character_follow", ["member_id"], unique=False
    )
    op.create_table(
        "gallery",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["character_id"], ["character.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_gallery_character_id"), "gallery", ["character_id"], unique=False)
    op.create_table(
        "gallery_media",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("gallery_id", sa.BigInteger(), nullable=False),
        sa.Column("media_id", sa.BigInteger(), nullable=False),
        sa.Column("content_order", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["gallery_id"], ["gallery.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_gallery_media_gallery_id"), "gallery_media", ["gallery_id"], unique=False
    )
    op.create_index(op.f("ix_gallery_media_media_id"), "gallery_media", ["media_id"], unique=False)
    op.create_table(
        "gallery_like",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("gallery_id", sa.BigInteger(), nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["gallery_id"], ["gallery.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_gallery_like_gallery_id"), "gallery_like", ["gallery_id"], unique=False)
    op.create_index(op.f("ix_gallery_like_member_id"), "gallery_like", ["member_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_gallery_like_member_id"), table_name="gallery_like")
    op.drop_index(op.f("ix_gallery_like_gallery_id"), table_name="gallery_like")
    op.drop_table("gallery_like")
    op.drop_index(op.f("ix_gallery_media_media_id"), table_name="gallery_media")
    op.drop_index(op.f("ix_gallery_media_gallery_id"), table_name="gallery_media")
    op.drop_table("gallery_media")
    op.drop_index(op.f("ix_gallery_character_id"), table_name="gallery")
    op.drop_table("gallery")
    op.drop_index(op.f("ix_character_follow_member_id"), table_name="character_follow")
    op.drop_index(op.f("ix_character_follow_character_id"), table_name="character_follow")
    op.drop_table("character_follow")
    op.drop_index(op.f("ix_member_social_auth_member_id"), table_name="member_social_auth")
    op.drop_table("member_social_auth")
    op.drop_index(op.f("ix_member_auth_member_id"), table_name="member_auth")
    op.drop_table("member_auth")
    op.drop_table("member")
