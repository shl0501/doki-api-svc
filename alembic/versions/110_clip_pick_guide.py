"""통화 클립마다 "언제 쓰는지" 문구와 선택 역할을 둔다.

감정 영상을 고르는 AI 는 지금까지 코드의 공용 문구(`clip_taxonomy.USE_WHEN`)를 이름으로 찾아
봤다. 캐릭터·단계마다 쓰는 영상 세트가 달라서(8월 세트, 감정 51편 세트 …) 같은 이름이라도
연기가 다르고, 세트에만 있는 이름은 공용 문구에 없다. 클립 행에 문구와 역할을 두고, 비어 있으면
예전처럼 공용 문구로 떨어진다. 기존 행은 비어 있어 동작이 같다.

Revision ID: 110_clip_pick_guide
Revises: 109_register_yoon_chaerin
"""
from alembic import op
import sqlalchemy as sa

revision = "110_clip_pick_guide"
down_revision = "109_register_yoon_chaerin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("character_clip", sa.Column("use_when", sa.Text(), nullable=True))
    op.add_column("character_clip", sa.Column("pick_role", sa.String(20), nullable=True))
    op.create_check_constraint(
        "ck_character_clip_pick_role", "character_clip", "pick_role IS NULL OR pick_role IN ('emotion','special')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_character_clip_pick_role", "character_clip", type_="check")
    op.drop_column("character_clip", "pick_role")
    op.drop_column("character_clip", "use_when")
