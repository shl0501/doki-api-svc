"""재배선 전 DAG 로 082 에 도달한 DB 를 위한 공략도 원장 수리.

`080_merge_paid_content_heads` 의 down_revision 은 결제 브랜치가 origin/main 을
병합하기 전까지 `("079_video_chatting_status_check", "056_paid_content_flag")` 였다.
그 DAG 사본으로 마이그레이션을 돌린 DB 는 `080_retire_relationship_axes` 와
`081_member_character_affinity` 를 건너뛴 채 결제 체인만 적용하고 버전이
`082_credit_commerce` 로 기록된다(dev metadata DB 가 그렇게 됐다). 머지 뒤 DAG 가
재배선돼 head 는 여전히 082 이므로 `alembic upgrade head` 는 current == head 라
no-op 로 끝나고, 이 DB 는 옛 4축 컬럼을 그대로 남긴 채 원장 컬럼을 영영 놓친다.
배포된 모델은 원장 컬럼을 읽으므로 `member_character` 를 읽는 모든 ORM 질의가
UndefinedColumn 으로 실패한다.

이 리비전은 그 누락을 복원한다. 멱등하게 쓴다 — 정상 체인을 전부 적용한 DB 에서는
080·081 이 이미 한 일이라 아무것도 하지 않고, 누락된 DB 에서는 옛 4축과 run
기준값을 지우고 원장 컬럼을 세운다. 어느 쪽에서 와도 같은 스키마에 수렴한다.

downgrade 는 컬럼의 모양만 되살린다. 값은 복원하지 않는다 — 080·081 과 같은 규칙이다.

Revision ID: 083_repair_affinity_ledger
Revises: 082_credit_commerce
Create Date: 2026-09-19
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "083_repair_affinity_ledger"
down_revision = "082_credit_commerce"
branch_labels = None
depends_on = None

_AXES = ("familiarity", "trust", "comfort", "attraction")


def upgrade() -> None:
    # 멱등이 offline `--sql` 에서도 성립해야 하므로 컬럼 존재 검사는 SQL 의
    # IF EXISTS·IF NOT EXISTS 로 한다 — Inspector 는 offline 모드에 없다.
    op.execute(
        "ALTER TABLE member_character "
        + ", ".join(f"DROP COLUMN IF EXISTS affinity_{axis}" for axis in _AXES)
        + ", DROP COLUMN IF EXISTS affinity_updated_at"
    )
    op.execute("ALTER TABLE chat_run_finalization DROP COLUMN IF EXISTS affinity_base")
    op.execute(
        "ALTER TABLE member_character "
        "ADD COLUMN IF NOT EXISTS affinity_score SMALLINT NOT NULL DEFAULT 0, "
        "ADD COLUMN IF NOT EXISTS affinity_offset SMALLINT NOT NULL DEFAULT 0, "
        "ADD COLUMN IF NOT EXISTS affinity_stage_targets JSONB, "
        "ADD COLUMN IF NOT EXISTS affinity_last_turn INTEGER, "
        "ADD COLUMN IF NOT EXISTS affinity_run_id VARCHAR(64)"
    )


def downgrade() -> None:
    op.drop_column("member_character", "affinity_run_id")
    op.drop_column("member_character", "affinity_last_turn")
    op.drop_column("member_character", "affinity_stage_targets")
    op.drop_column("member_character", "affinity_offset")
    op.drop_column("member_character", "affinity_score")
    for axis in _AXES:
        column = f"affinity_{axis}"
        op.add_column(
            "member_character",
            sa.Column(column, sa.Integer(), nullable=False, server_default=sa.text("0")),
        )
        op.alter_column("member_character", column, server_default=None)
    op.add_column(
        "member_character",
        sa.Column("affinity_updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "chat_run_finalization",
        sa.Column("affinity_base", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
