"""add character_video catalog table

Revision ID: 013_character_video
Revises: 012_user_credit_unique
Create Date: 2026-07-15

캐릭터가 대화·통화에서 재생하는 AI 선택용 영상 카탈로그. 파일은 media/file_store를
재사용하고, 이 테이블은 AI 선택 메타데이터(context·trigger·description·emotion·intent)만
가진다. shorts·gallery와 같은 "콘텐츠 종류별 전용 테이블 + media 참조" 패턴을 따른다.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "013_character_video"
down_revision: Union[str, None] = "012_user_credit_unique"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "character_video",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column("media_id", sa.BigInteger(), nullable=False),
        sa.Column("context", sa.String(length=50), nullable=False),
        sa.Column("trigger", sa.String(length=100), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("emotion", sa.String(length=50), nullable=True),
        sa.Column("intent", sa.String(length=50), nullable=True),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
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
        op.f("ix_character_video_character_id"), "character_video", ["character_id"], unique=False
    )
    op.create_index(
        op.f("ix_character_video_media_id"), "character_video", ["media_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_character_video_media_id"), table_name="character_video")
    op.drop_index(op.f("ix_character_video_character_id"), table_name="character_video")
    op.drop_table("character_video")
