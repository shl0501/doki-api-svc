"""add character_video.mood_from (speaking transition start mood)

Revision ID: 019_video_mood_from
Revises: 018_video_play_type
Create Date: 2026-07-21

speaking 영상은 '시작 무드 → 도착 무드' 전환(예: happy→bad)이다.
도착 무드는 emotion, 시작 무드는 mood_from에 저장한다(idle/reaction은 mood_from None).
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "019_video_mood_from"
down_revision: Union[str, None] = "018_video_play_type"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "character_video",
        sa.Column("mood_from", sa.String(length=50), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("character_video", "mood_from")
