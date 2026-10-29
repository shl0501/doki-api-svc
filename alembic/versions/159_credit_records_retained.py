"""탈퇴 때 크레딧 거래 기록을 지우지 않고 회원에서 끊어 남긴다.

처리방침은 결제·크레딧 항목(크레딧 증감 내역 포함)을 「대금결제·공급 기록 5년」 보존하고, 약관
제11조는 「거래기록은 분리 보관」이라고 적었다. 050 이 `payment` 를 그렇게 바꿨지만 원장 쪽은
`CASCADE` 로 남아, 탈퇴가 원장·구매 기록을 지웠다. 게다가 ORM 이 원장을 먼저 지우는 동안 그 행을
가리키는 상품 구매(NO ACTION)·특별행동 권한(RESTRICT)이 남아 있어, 크레딧으로 무언가를 산 회원은
탈퇴 자체가 `ForeignKeyViolation` 으로 실패했다.

여섯 표의 회원·지갑 끈을 `SET NULL` 로 바꾼다. 지갑(`user_credit`)과 나머지 회원 데이터는 그대로
지워진다.

downgrade 는 끈이 빈 행(탈퇴한 회원의 기록)이 하나라도 있으면 거부한다. 법정 보존 기록을 지우거나
가짜 회원에 붙일 수 없어서다.

Revision ID: 159_credit_records_retained
Revises: 158_home_banner
Create Date: 2026-10-29
"""

import sqlalchemy as sa
from alembic import op


revision = "159_credit_records_retained"
down_revision = "158_home_banner"
branch_labels = None
depends_on = None


#: (표, 칸, 가리키는 표)
RETAINED = [
    ("credit_history", "member_id", "member"),
    ("credit_history", "user_credit_id", "user_credit"),
    ("credit_lot", "user_credit_id", "user_credit"),
    ("member_product_purchase", "member_id", "member"),
    ("member_special_clip_entitlement", "member_id", "member"),
    ("member_photo_unlock", "member_id", "member"),
]


def _fk_name(table: str, column: str) -> str | None:
    inspector = sa.inspect(op.get_bind())
    return next(
        (
            fk["name"]
            for fk in inspector.get_foreign_keys(table)
            if fk.get("name") and fk.get("constrained_columns") == [column]
        ),
        None,
    )


def _replace_fk(table: str, column: str, target: str, *, ondelete: str, name: str) -> None:
    current = _fk_name(table, column)
    if current is not None:
        op.drop_constraint(current, table, type_="foreignkey")
    op.create_foreign_key(name, table, target, [column], ["id"], ondelete=ondelete)


def upgrade() -> None:
    for table, column, target in RETAINED:
        op.alter_column(table, column, existing_type=sa.BigInteger(), nullable=True)
        _replace_fk(
            table, column, target, ondelete="SET NULL", name=f"fk_{table}_{column}_retained"
        )


def downgrade() -> None:
    bind = op.get_bind()
    for table, column, _ in RETAINED:
        detached = bind.scalar(sa.text(f"SELECT count(*) FROM {table} WHERE {column} IS NULL"))
        if detached:
            raise RuntimeError(
                f"{table}.{column} 가 빈 행이 {detached}개 있다 — 탈퇴 회원의 보존 기록이라 되돌릴 수 없다"
            )
    for table, column, target in RETAINED:
        _replace_fk(
            table, column, target, ondelete="CASCADE", name=f"{table}_{column}_fkey"
        )
        op.alter_column(table, column, existing_type=sa.BigInteger(), nullable=False)
