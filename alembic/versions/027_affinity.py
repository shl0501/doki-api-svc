"""누적 호감도 4축.

chat-svc 의 4축은 판(run) 하나 안에서만 산다 — 새 판은 늘 기준값에서 다시 시작한다.
그건 판정 재료이지 누적 호감도가 아니다. 판이 끝날 때마다 그 판의 성과를 여기에 더해
"이 사람이 나를 얼마나 좋아하는가"를 이쪽이 소유한다.

Revision ID: 027_affinity
Revises: 026_relationship_stage
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "027_affinity"
down_revision = "026_relationship_stage"
branch_labels = None
depends_on = None

_AXES = ("familiarity", "trust", "comfort", "attraction")


def upgrade() -> None:
    for axis in _AXES:
        op.add_column(
            "member_character",
            sa.Column(
                f"affinity_{axis}", sa.Integer(), nullable=False, server_default="0"
            ),
        )
    op.add_column(
        "member_character",
        sa.Column("affinity_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    # 진행 중인 판의 시작값. 끝날 때 빼서 성과를 구한다.
    op.add_column(
        "member_character",
        sa.Column("affinity_base", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("member_character", "affinity_base")
    op.drop_column("member_character", "affinity_updated_at")
    for axis in reversed(_AXES):
        op.drop_column("member_character", f"affinity_{axis}")
