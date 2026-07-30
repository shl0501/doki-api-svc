"""add tag + media_tag for media-level tagging (profile·shorts·gallery)

Revision ID: 016_media_tags
Revises: 015_character_swipe
Create Date: 2026-07-18

profile·shorts·gallery 사진/영상은 모두 media 행을 참조하므로, 태그를 media에 직접
붙여(media_tag) 세 종류를 한 구조로 태깅한다. tag는 정규화 사전(name UNIQUE)이라
같은 키워드를 한 행으로 재사용해 추천 집계를 단순화한다.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "016_media_tags"
down_revision: Union[str, None] = "015_character_swipe"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tag",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("category", sa.String(length=50), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_tag_name"),
    )
    op.create_index(op.f("ix_tag_name"), "tag", ["name"], unique=True)

    op.create_table(
        "media_tag",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("media_id", sa.BigInteger(), nullable=False),
        sa.Column("tag_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["media_id"], ["media.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tag_id"], ["tag.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("media_id", "tag_id", name="uq_media_tag_media_tag"),
    )
    op.create_index(
        op.f("ix_media_tag_media_id"), "media_tag", ["media_id"], unique=False
    )
    op.create_index(
        op.f("ix_media_tag_tag_id"), "media_tag", ["tag_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_media_tag_tag_id"), table_name="media_tag")
    op.drop_index(op.f("ix_media_tag_media_id"), table_name="media_tag")
    op.drop_table("media_tag")
    op.drop_index(op.f("ix_tag_name"), table_name="tag")
    op.drop_table("tag")
