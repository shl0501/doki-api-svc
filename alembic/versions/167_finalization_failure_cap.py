"""Add the finalization failure cap columns — 정산 재시도 상한.

`chat_run_finalization` 에 세 칸을 더한다. 상태 값은 그대로다.

- `first_failed_at`: 상한이 세는 첫 정산 실패 시각. 성공하면 비운다.
- `cap_failure_count`: 상한이 세는 실패 수(기본 0). chat-svc 가 응답했는데도 정산할 수 없었던
  경우만 세고, 전송 실패는 세지 않는다.
- `closed_reason`: 정산 없는 종료로 넘긴 까닭(`FAILURE_CAP`·`ASSESSMENT_BLOCKED`·`OPS_CLOSE`).

새 칸은 비어 있거나 0 인 채로 들어가며, 쓰는 코드는 설정 스위치가 꺼진 채 배포된다.
downgrade 는 세 칸을 지운다.

Revision ID: 167_finalization_failure_cap
Revises: 166_shorts_post_captions
Create Date: 2026-11-02
"""

import sqlalchemy as sa
from alembic import op


revision = "167_finalization_failure_cap"
down_revision = "166_shorts_post_captions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chat_run_finalization",
        sa.Column("first_failed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "chat_run_finalization",
        sa.Column(
            "cap_failure_count", sa.Integer(), nullable=False, server_default="0"
        ),
    )
    op.add_column(
        "chat_run_finalization",
        sa.Column("closed_reason", sa.String(64), nullable=True),
    )


def downgrade() -> None:
    # contract-step: upgrade 는 비어 있는 칸 추가뿐(expand)이다. 지우는 것은 downgrade 의 새 칸이고,
    # 그때 도는 166 이하 이미지는 이 칸을 모른다.
    op.drop_column("chat_run_finalization", "closed_reason")
    op.drop_column("chat_run_finalization", "cap_failure_count")
    op.drop_column("chat_run_finalization", "first_failed_at")
