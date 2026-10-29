"""Drop payment.prepare_available_at — the worker no longer retries pre-registration.

결제사 준비 호출(포트원 사전등록)을 다시 거는 입구는 같은 멱등 키의 재요청 하나다.
worker 가 같은 주문에 사전등록을 따로 걸다가 요청 경로가 만든 READY 를 덮어쓰던 경주
(F01 ①)를 없애려고 worker 의 재시도를 걷었다. 그래서 worker 몫의 재시도 시각
`prepare_available_at` 과 그 인덱스가 쓸모없어졌다. worker 는 기한 지난 PREPARING 만
닫으므로 그 조회에 맞는 부분 인덱스로 바꾼다.

downgrade 는 칸과 인덱스를 되살리고, 남아 있는 PREPARING 주문에 지금 시각을 넣어 옛
worker 가 다시 집을 수 있게 한다.

Revision ID: 156_payment_prepare_entry
Revises: 155_shorts_media_size_adult
Create Date: 2026-10-29
"""

import sqlalchemy as sa
from alembic import op


revision = "156_payment_prepare_entry"
down_revision = "155_shorts_media_size_adult"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_payment_prepare_due", table_name="payment")
    op.drop_column("payment", "prepare_available_at")
    op.create_index(
        "ix_payment_preparing_expiry",
        "payment",
        ["expires_at", "id"],
        unique=False,
        postgresql_where=sa.text("status = 'PREPARING'"),
    )


def downgrade() -> None:
    op.drop_index("ix_payment_preparing_expiry", table_name="payment")
    op.add_column(
        "payment", sa.Column("prepare_available_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute(
        "UPDATE payment SET prepare_available_at = now() WHERE status = 'PREPARING'"
    )
    op.create_index(
        "ix_payment_prepare_due",
        "payment",
        ["prepare_available_at", "id"],
        unique=False,
    )
