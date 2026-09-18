"""은퇴한 4축과 run 기준값 컬럼을 지운다.

Task 1에서 쌍 단위 4축 누적이 멈춘 뒤 `member_character`의
`affinity_familiarity`·`affinity_trust`·`affinity_comfort`·`affinity_attraction`과
`affinity_updated_at`은 어떤 코드에서도 읽거나 쓰지 않는다. `027_affinity`는 이력이라
그대로 두고, 새 DB에서는 027이 만든 컬럼을 이 리비전에서 제거한다.

`chat_run_finalization.affinity_base`는 run이 시작할 때의 네 축을 담던 값이다. 축이
상태에서 사라졌으므로 이제 담을 값 자체가 없어 함께 제거한다.

downgrade는 컬럼의 모양만 되살린다. 값은 복원하지 않는다. 네 정수 컬럼은 옛 DDL처럼
`nullable=False`이고 server_default가 없었으므로, 기존 행을 채우기 위한 임시 default를
붙였다가 즉시 떼어 낸다. `affinity_updated_at`과 run 기준값은 nullable로 되살린다.

Revision ID: 080_retire_relationship_axes
Revises: 079_video_chatting_status_check
Create Date: 2026-09-18
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "080_retire_relationship_axes"
down_revision = "079_video_chatting_status_check"
branch_labels = None
depends_on = None

_AXES = ("familiarity", "trust", "comfort", "attraction")


def upgrade() -> None:
    for axis in _AXES:
        op.drop_column("member_character", f"affinity_{axis}")
    op.drop_column("member_character", "affinity_updated_at")
    op.drop_column("chat_run_finalization", "affinity_base")


def downgrade() -> None:
    for axis in _AXES:
        column = f"affinity_{axis}"
        op.add_column(
            "member_character",
            sa.Column(
                column,
                sa.Integer(),
                nullable=False,
                server_default=sa.text("0"),
            ),
        )
        op.alter_column("member_character", column, server_default=None)
    op.add_column(
        "member_character",
        sa.Column("affinity_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "chat_run_finalization",
        sa.Column(
            "affinity_base",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
