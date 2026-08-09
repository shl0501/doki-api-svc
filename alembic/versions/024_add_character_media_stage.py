"""add character_media.stage (stage_preview 슬롯)

Revision ID: 024_media_stage
Revises: 023_clip_stage
Create Date: 2026-08-04

관계 단계가 오르면 캐릭터의 의상·장소가 통째로 바뀐다(ADR-0016). 통화 클립뿐 아니라
"이번 단계의 그 사람"을 보여 주는 미리보기 영상도 단계마다 하나씩 필요하다.

character_media 는 이미 자산 1 : 배치 N 이라 같은 media 에 배치를 여러 개 달 수 있다.
영상 한 편을 프로필 영상(explore_video)으로도 단계 미리보기(stage_preview)로도 쓸 때
행만 둘이고 S3 파일은 하나로 유지된다.

기존 행은 전부 stage=NULL 이다. explore_video·profile_photo 는 단계와 무관하다.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "024_media_stage"
down_revision: Union[str, None] = "023_clip_stage"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("character_media", sa.Column("stage", sa.SmallInteger(), nullable=True))
    # 단계 미리보기 조회는 (캐릭터, 슬롯, 단계)로 들어온다.
    op.create_index(
        "ix_character_media_character_usage_stage",
        "character_media",
        ["character_id", "usage_type", "stage"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_character_media_character_usage_stage", table_name="character_media")
    op.drop_column("character_media", "stage")
