"""add character_video.play_type (idle|speaking|reaction)

Revision ID: 018_video_play_type
Revises: 017_character_profile
Create Date: 2026-07-20

통화 영상을 재생 역할로 구분한다: idle(디폴트·무드별 루프)·speaking(TTS 발화)·reaction(반응).
emotion을 무드(happy|neutral|bad)로 재사용하고, play_type으로 역할을 나눈다.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "018_video_play_type"
down_revision: Union[str, None] = "017_character_profile"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "character_video",
        sa.Column("play_type", sa.String(length=20), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("character_video", "play_type")
