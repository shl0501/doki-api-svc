"""add character_clip.stage

Revision ID: 023_clip_stage
Revises: 022_character_photo
Create Date: 2026-08-04

관계 단계가 오르면 캐릭터의 통화 세트가 통째로 바뀐다(ADR-0015의 stage 축). 단계 하나가
64편 한 벌이고 세트끼리 clip_key가 겹치므로, (character_id, clip_key)만으로는 자산을
특정할 수 없다. stage를 유일 제약에 넣어 단계별 세트가 서로를 덮어쓰지 않게 한다.

기존 행은 전부 stage=1이다. 지금까지 만든 세트가 곧 1단계 세트다.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "023_clip_stage"
down_revision: Union[str, None] = "022_character_photo"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "character_clip",
        sa.Column("stage", sa.SmallInteger(), server_default="1", nullable=False),
    )
    # 유일 제약에 stage를 더한다. 이름은 그대로 두어 코드·문서의 참조를 유지한다.
    op.drop_constraint("uq_character_clip_key_generation", "character_clip", type_="unique")
    op.create_unique_constraint(
        "uq_character_clip_key_generation",
        "character_clip",
        ["character_id", "clip_key", "stage", "generation"],
    )
    # 통화 조회는 항상 (캐릭터, 단계, live)로 들어온다.
    op.create_index(
        "ix_character_clip_character_stage",
        "character_clip",
        ["character_id", "stage", "status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_character_clip_character_stage", table_name="character_clip")
    op.drop_constraint("uq_character_clip_key_generation", "character_clip", type_="unique")
    op.create_unique_constraint(
        "uq_character_clip_key_generation",
        "character_clip",
        ["character_id", "clip_key", "generation"],
    )
    op.drop_column("character_clip", "stage")
