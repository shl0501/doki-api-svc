"""add chatting tables

Revision ID: 006_chatting
Revises: 005_credit
Create Date: 2026-06-23

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "006_chatting"
down_revision: Union[str, None] = "005_credit"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "member_character",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["character_id"], ["character.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_member_character_character_id"), "member_character", ["character_id"], unique=False
    )
    op.create_index(
        op.f("ix_member_character_member_id"), "member_character", ["member_id"], unique=False
    )
    op.create_table(
        "chatting_room",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_character_id", sa.BigInteger(), nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column("last_chatting_id", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(["character_id"], ["character.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["member_character_id"], ["member_character.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_chatting_room_character_id"), "chatting_room", ["character_id"], unique=False
    )
    op.create_index(
        op.f("ix_chatting_room_member_character_id"),
        "chatting_room",
        ["member_character_id"],
        unique=False,
    )
    op.create_index(op.f("ix_chatting_room_member_id"), "chatting_room", ["member_id"], unique=False)
    op.create_table(
        "chatting_history",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("chatting_room_id", sa.BigInteger(), nullable=False),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("sender_type", sa.String(length=50), nullable=True),
        sa.Column("message_type", sa.String(length=50), nullable=True),
        sa.ForeignKeyConstraint(["chatting_room_id"], ["chatting_room.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_chatting_history_chatting_room_id"),
        "chatting_history",
        ["chatting_room_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_chatting_room_last_chatting_id",
        "chatting_room",
        "chatting_history",
        ["last_chatting_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        op.f("ix_chatting_room_last_chatting_id"), "chatting_room", ["last_chatting_id"], unique=False
    )
    op.create_table(
        "chatting_media",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("media_id", sa.BigInteger(), nullable=False),
        sa.Column("chatting_history_id", sa.BigInteger(), nullable=False),
        sa.Column("content_order", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["chatting_history_id"], ["chatting_history.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_chatting_media_chatting_history_id"),
        "chatting_media",
        ["chatting_history_id"],
        unique=False,
    )
    op.create_index(op.f("ix_chatting_media_media_id"), "chatting_media", ["media_id"], unique=False)
    op.create_table(
        "vedio_chatting",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_character_id", sa.BigInteger(), nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["character_id"], ["character.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["member_character_id"], ["member_character.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_vedio_chatting_character_id"), "vedio_chatting", ["character_id"], unique=False
    )
    op.create_index(
        op.f("ix_vedio_chatting_member_character_id"),
        "vedio_chatting",
        ["member_character_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_vedio_chatting_member_id"), "vedio_chatting", ["member_id"], unique=False
    )
    op.create_table(
        "video_chatting_history",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("video_chatting_id", sa.BigInteger(), nullable=False),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("sender_type", sa.String(length=50), nullable=True),
        sa.ForeignKeyConstraint(["video_chatting_id"], ["vedio_chatting.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_video_chatting_history_video_chatting_id"),
        "video_chatting_history",
        ["video_chatting_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_video_chatting_history_video_chatting_id"), table_name="video_chatting_history"
    )
    op.drop_table("video_chatting_history")
    op.drop_index(op.f("ix_vedio_chatting_member_id"), table_name="vedio_chatting")
    op.drop_index(op.f("ix_vedio_chatting_member_character_id"), table_name="vedio_chatting")
    op.drop_index(op.f("ix_vedio_chatting_character_id"), table_name="vedio_chatting")
    op.drop_table("vedio_chatting")
    op.drop_index(op.f("ix_chatting_media_media_id"), table_name="chatting_media")
    op.drop_index(op.f("ix_chatting_media_chatting_history_id"), table_name="chatting_media")
    op.drop_table("chatting_media")
    op.drop_constraint("fk_chatting_room_last_chatting_id", "chatting_room", type_="foreignkey")
    op.drop_index(op.f("ix_chatting_room_last_chatting_id"), table_name="chatting_room")
    op.drop_index(op.f("ix_chatting_history_chatting_room_id"), table_name="chatting_history")
    op.drop_table("chatting_history")
    op.drop_index(op.f("ix_chatting_room_member_id"), table_name="chatting_room")
    op.drop_index(op.f("ix_chatting_room_member_character_id"), table_name="chatting_room")
    op.drop_index(op.f("ix_chatting_room_character_id"), table_name="chatting_room")
    op.drop_table("chatting_room")
    op.drop_index(op.f("ix_member_character_member_id"), table_name="member_character")
    op.drop_index(op.f("ix_member_character_character_id"), table_name="member_character")
    op.drop_table("member_character")
