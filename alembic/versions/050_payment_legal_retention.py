"""탈퇴 시 결제 원장을 삭제하지 않고 회원 정보와 분리 보관한다."""

import sqlalchemy as sa
from alembic import op

revision = "050_payment_legal_retention"
down_revision = "049_terms_document_retirement"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    columns = {column["name"]: column for column in inspector.get_columns("payment")}

    if "created_at" not in columns:
        # 기존 결제행은 마이그레이션 시각을 보수적인 보존기간 시작점으로 삼는다.
        op.add_column(
            "payment",
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )

    if not columns["member_id"]["nullable"]:
        op.alter_column("payment", "member_id", existing_type=sa.BigInteger(), nullable=True)

    foreign_keys = {
        fk["name"]: fk for fk in inspector.get_foreign_keys("payment") if fk.get("name")
    }
    member_fk = next(
        (
            fk
            for fk in foreign_keys.values()
            if fk.get("constrained_columns") == ["member_id"]
        ),
        None,
    )
    if member_fk is not None:
        op.drop_constraint(member_fk["name"], "payment", type_="foreignkey")
    op.create_foreign_key(
        "fk_payment_member_retained",
        "payment",
        "member",
        ["member_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    # SET NULL로 분리된 과거 결제행 때문에 member_id NOT NULL/CASCADE로 안전하게
    # 되돌릴 수 없다. 법정 보존 원장도 삭제하지 않는다.
    pass
