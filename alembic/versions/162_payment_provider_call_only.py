"""Drop payment.prepare_* — the provider-call lease columns now live only under provider_call_*.

migration 161 이 더한 새 칸(`provider_call_*`)으로 판정과 쓰기를 모두 옮기고 옛 칸을 지운다.
ADR-0021 Amendment 2026-10-31 의 2~4단계를 한 릴리스로 합친 것이다.

지우기 전에 새 칸을 옛 칸 값으로 한 번 더 맞춘다. 161 의 코드는 두 칸에 같은 값을 쓰지만,
161 배포 중에 돈 160 이하 이미지는 옛 칸에만 썼다. 그 행에서는 옛 칸이 맞는 값이다.

downgrade 는 옛 칸을 다시 만들고 새 칸 값을 복사한다(161 이미지는 옛 칸으로 판정한다).

Revision ID: 162_payment_provider_call_only
Revises: 161_payment_provider_call
Create Date: 2026-10-31
"""

import sqlalchemy as sa
from alembic import op


revision = "162_payment_provider_call_only"
down_revision = "161_payment_provider_call"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "UPDATE payment SET "
        "provider_call_attempts = prepare_attempt_count, "
        "provider_call_holder = prepare_claim_token, "
        "provider_call_held_until = prepare_claim_until, "
        "provider_call_last_error = prepare_last_error_code "
        "WHERE provider_call_attempts IS DISTINCT FROM prepare_attempt_count "
        "OR provider_call_holder IS DISTINCT FROM prepare_claim_token "
        "OR provider_call_held_until IS DISTINCT FROM prepare_claim_until "
        "OR provider_call_last_error IS DISTINCT FROM prepare_last_error_code"
    )
    # contract-step: 옛 칸을 읽는 것은 161 이미지뿐이다. 161 은 dev 에만 배포됐고, 이 리비전이
    # 도는 동안 남은 161 태스크의 결제 조회가 잠시 실패하는 것을 받아들인다(2026-10-31 결정).
    op.drop_column("payment", "prepare_last_error_code")
    op.drop_column("payment", "prepare_claim_until")
    op.drop_column("payment", "prepare_claim_token")
    op.drop_column("payment", "prepare_attempt_count")


def downgrade() -> None:
    op.add_column(
        "payment",
        sa.Column(
            "prepare_attempt_count", sa.Integer(), nullable=False, server_default="0"
        ),
    )
    op.add_column("payment", sa.Column("prepare_claim_token", sa.Uuid(), nullable=True))
    op.add_column(
        "payment",
        sa.Column("prepare_claim_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "payment", sa.Column("prepare_last_error_code", sa.String(64), nullable=True)
    )
    op.execute(
        "UPDATE payment SET "
        "prepare_attempt_count = provider_call_attempts, "
        "prepare_claim_token = provider_call_holder, "
        "prepare_claim_until = provider_call_held_until, "
        "prepare_last_error_code = provider_call_last_error"
    )
