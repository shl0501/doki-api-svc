"""add character_photo / member_photo_unlock

Revision ID: 022_character_photo
Revises: 021_character_clip
Create Date: 2026-08-03

캐릭터가 채팅에서 보내는 사진을 자산으로 저장한다. chatting_media는 '이미 보낸 사진'을
기록하는 자리라 보낼 후보를 고르는 데 쓸 수 없어서, character_clip이 통화 클립에 하는
역할을 사진에 대해 하는 표를 둔다. 파일은 기존 media/file_store를 재사용한다(ADR-0007).

고르는 축은 scenario와 mood 둘이다. scenario가 배경·의상·시간대를 통째로 묶으므로 그
축들을 컬럼으로 두지 않는다.

유료 사진은 access_tier='paid' + unlock_cost로 표시하고, 누가 무엇을 풀었는지는
member_photo_unlock에 남긴다. (member_id, character_photo_id) 유일 제약이 이중 결제를 막는다.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "022_character_photo"
down_revision: Union[str, None] = "021_character_clip"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "character_photo",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column("media_id", sa.BigInteger(), nullable=False),
        sa.Column("photo_key", sa.String(length=150), nullable=False),
        sa.Column("scenario", sa.String(length=100), nullable=False),
        sa.Column("mood", sa.String(length=20), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=True),
        sa.Column("access_tier", sa.String(length=20), server_default="free", nullable=False),
        sa.Column("unlock_cost", sa.Integer(), nullable=True),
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
        sa.UniqueConstraint("character_id", "photo_key", name="uq_character_photo_key"),
    )
    op.create_index(
        "ix_character_photo_character_id", "character_photo", ["character_id"], unique=False
    )
    op.create_index("ix_character_photo_media_id", "character_photo", ["media_id"], unique=False)
    op.create_index(
        "ix_character_photo_character_status",
        "character_photo",
        ["character_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_character_photo_scenario",
        "character_photo",
        ["character_id", "scenario", "mood"],
        unique=False,
    )

    op.create_table(
        "member_photo_unlock",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("character_photo_id", sa.BigInteger(), nullable=False),
        sa.Column("spent_credit", sa.Integer(), nullable=True),
        sa.Column("credit_history_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "unlocked_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["character_photo_id"], ["character_photo.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["credit_history_id"], ["credit_history.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("member_id", "character_photo_id", name="uq_member_photo_unlock"),
    )
    op.create_index(
        "ix_member_photo_unlock_member_id", "member_photo_unlock", ["member_id"], unique=False
    )
    op.create_index(
        "ix_member_photo_unlock_photo_id",
        "member_photo_unlock",
        ["character_photo_id"],
        unique=False,
    )
    op.create_index(
        "ix_member_photo_unlock_credit_history_id",
        "member_photo_unlock",
        ["credit_history_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_member_photo_unlock_credit_history_id", table_name="member_photo_unlock")
    op.drop_index("ix_member_photo_unlock_photo_id", table_name="member_photo_unlock")
    op.drop_index("ix_member_photo_unlock_member_id", table_name="member_photo_unlock")
    op.drop_table("member_photo_unlock")

    op.drop_index("ix_character_photo_scenario", table_name="character_photo")
    op.drop_index("ix_character_photo_character_status", table_name="character_photo")
    op.drop_index("ix_character_photo_media_id", table_name="character_photo")
    op.drop_index("ix_character_photo_character_id", table_name="character_photo")
    op.drop_table("character_photo")
