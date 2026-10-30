"""Add payment.provider_call_* — the provider-call lease columns under their general name.

결제사 호출 임대와 시도 기록 네 칸은 처음 쓴 곳(포트원 사전등록) 이름 `prepare_*` 로
생겼지만, 지금은 PayPal 주문 생성·빌링키 결제도 같은 칸을 쓴다. 이름을 쓰임에 맞춘다.

    prepare_claim_token      → provider_call_holder
    prepare_claim_until      → provider_call_held_until
    prepare_attempt_count    → provider_call_attempts
    prepare_last_error_code  → provider_call_last_error

API 배포는 마이그레이션을 먼저 돌리고 태스크를 차례로 바꾸므로 옛 릴리스가 새 스키마
위에서 잠시 같이 돈다. 그래서 RENAME 하지 않고 네 단계로 옮긴다(ADR-0021 Amendment
2026-10-31). 이 마이그레이션은 1단계다 — 새 칸을 더하고 옛 값을 복사한다. 이 릴리스의
코드는 두 칸에 같이 쓰고 옛 칸으로 판정한다. 옛 칸은 4단계 마이그레이션이 지운다.

downgrade 는 새 칸만 지운다(옛 칸에 같은 값이 있다).

Revision ID: 161_payment_provider_call
Revises: 160_trade_party
Create Date: 2026-10-31
"""

import sqlalchemy as sa
from alembic import op


revision = "161_payment_provider_call"
down_revision = "160_trade_party"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "payment",
        sa.Column(
            "provider_call_attempts", sa.Integer(), nullable=False, server_default="0"
        ),
    )
    op.add_column(
        "payment", sa.Column("provider_call_holder", sa.Uuid(), nullable=True)
    )
    op.add_column(
        "payment",
        sa.Column("provider_call_held_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "payment", sa.Column("provider_call_last_error", sa.String(64), nullable=True)
    )
    op.execute(
        "UPDATE payment SET "
        "provider_call_attempts = prepare_attempt_count, "
        "provider_call_holder = prepare_claim_token, "
        "provider_call_held_until = prepare_claim_until, "
        "provider_call_last_error = prepare_last_error_code "
        "WHERE prepare_attempt_count <> 0 "
        "OR prepare_claim_token IS NOT NULL "
        "OR prepare_claim_until IS NOT NULL "
        "OR prepare_last_error_code IS NOT NULL"
    )


def downgrade() -> None:
    # contract-step: upgrade 는 칸 추가뿐(expand)이다. 지우는 것은 downgrade 의 새 칸이고, 그때 돌
    # 160 이하 이미지는 새 칸을 모른다.
    op.drop_column("payment", "provider_call_last_error")
    op.drop_column("payment", "provider_call_held_until")
    op.drop_column("payment", "provider_call_holder")
    op.drop_column("payment", "provider_call_attempts")
