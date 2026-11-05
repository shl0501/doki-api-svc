"""외부 콜백의 「처리 못 한 알림」 표와 포트원 웹훅 처리 끝 시각을 더한다(확장 단계).

왜: 2026-11-04 ADR-0035 X10 콜백 규칙 — 인증을 통과했고 다시 받아도 결과가 같은 실패는
「처리 못 한 알림」 행으로 남기고 2xx, 다시 받으면 결과가 달라질 수 있는 실패는 5xx 로
재전송을 받는다(99-종합 §7-4 순번 7, F28 ③).

- `unprocessed_callback`: 새 빈 표. 옛 이미지는 읽지 않는다.
- `payment_webhook.processed_at`: NULL 허용 칸. 포트원 재전송은 같은 (tid, status) 로 오므로
  지금까지는 두 번째 수신을 모두 「중복」으로 버렸다. 처리가 끝나지 않은(5xx) 수신만 다시
  처리하려고 끝난 시각을 남긴다. 이미 받은 행은 처리가 끝난 것으로 채운다(받은 시각) —
  옛 코드는 받으면 늘 200 이었으므로 다시 처리할 것이 없다. 옛 이미지는 이 칸을 모른다.

Revision ID: 182_unprocessed_callback
Revises: 181_billing_allowed_countries
Create Date: 2026-11-04
"""

import sqlalchemy as sa
from alembic import op


revision = "182_unprocessed_callback"
down_revision = "181_billing_allowed_countries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "unprocessed_callback",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("external_id", sa.String(255), nullable=False),
        sa.Column("event_type", sa.String(100)),
        sa.Column("error_code", sa.String(64), nullable=False),
        sa.Column("reason", sa.Text()),
        sa.Column("payload", sa.Text()),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint(
            "source", "external_id", "error_code", name="uq_unprocessed_callback_source_external_code"
        ),
    )
    op.add_column(
        "payment_webhook", sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.execute("UPDATE payment_webhook SET processed_at = received_at WHERE processed_at IS NULL")


# contract-step: 되돌리기는 롤링 창 밖이다. 새 표와 새 칸만 지운다.
def downgrade() -> None:
    op.drop_column("payment_webhook", "processed_at")
    op.drop_table("unprocessed_callback")
