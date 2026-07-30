"""reshape character into a profile entity: drop social fields, add bio fields

Revision ID: 017_character_profile
Revises: 016_media_tags
Create Date: 2026-07-18

character를 신상정보(프로필) 중심으로 재정렬한다.
제거: total_follower(팔로워 캐시 카운터)·is_online·introduce(한줄 소개).
추가: gender·age(string)·description(캐릭터 소개)·job·height(string)·hobby·likes·tmi.
팔로워 수 기능은 응답에서 제거하고, character_follow(팔로우 관계 기록)는 유지한다.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "017_character_profile"
down_revision: Union[str, None] = "016_media_tags"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("character", sa.Column("gender", sa.String(length=50), nullable=True))
    op.add_column("character", sa.Column("age", sa.String(length=20), nullable=True))
    op.add_column("character", sa.Column("description", sa.Text(), nullable=True))
    op.add_column("character", sa.Column("job", sa.String(length=100), nullable=True))
    op.add_column("character", sa.Column("height", sa.String(length=20), nullable=True))
    op.add_column("character", sa.Column("hobby", sa.String(length=255), nullable=True))
    op.add_column("character", sa.Column("likes", sa.String(length=255), nullable=True))
    op.add_column("character", sa.Column("tmi", sa.Text(), nullable=True))

    op.drop_column("character", "total_follower")
    op.drop_column("character", "is_online")
    op.drop_column("character", "introduce")


def downgrade() -> None:
    op.add_column("character", sa.Column("introduce", sa.Text(), nullable=True))
    op.add_column(
        "character",
        sa.Column(
            "is_online",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.add_column(
        "character", sa.Column("total_follower", sa.Integer(), nullable=True)
    )

    op.drop_column("character", "tmi")
    op.drop_column("character", "likes")
    op.drop_column("character", "hobby")
    op.drop_column("character", "height")
    op.drop_column("character", "job")
    op.drop_column("character", "description")
    op.drop_column("character", "age")
    op.drop_column("character", "gender")
