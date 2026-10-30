"""거래 기록은 회원이 아니라 거래 당사자를 가리킨다.

050·159 는 탈퇴해도 거래 기록을 남기려고 회원 끈을 `SET NULL` 로 비웠다. 그러면 늘 상대가 있는
기록을 스키마가 말하지 못하고, 탈퇴 뒤 기록이 누구의 것이었는지도 사라진다. 그래서 번호를
발급하는 `party` 를 두고 회원은 그 번호를 그대로 쓴다(`member.id` → `party.id`). 거래 표는
`party_id NOT NULL` 로 당사자를 가리키고, 탈퇴는 회원 행만 지운다.

    payment.member_id                          → party_id
    user_credit.user_id                        → party_id
    credit_history.member_id                   → party_id
    member_product_purchase.member_id          → party_id
    member_shorts_entitlement.member_id        → party_id   (전에는 탈퇴 때 지워졌다)
    member_special_clip_entitlement.member_id  → party_id
    member_photo_unlock.member_id              → party_id
    content_report.member_id                   → party_id   (전에는 탈퇴 때 지워졌다) + resolved_at
    credit_history·credit_lot.user_credit_id   NOT NULL·CASCADE 로 되돌린다

이미 회원 끈이 빈 행은 이렇게 옮긴다.
- 지급 전에 환불된 스토어 거래(묘비: 스토어·CANCELLED·지급 0)는 거래마다 새 당사자를 받는다.
- 나머지(050·159 이후 탈퇴한 회원의 기록)는 누구 것인지 되살릴 수 없으므로 「미상」 당사자 하나로
  모으고, 지갑이 빈 원장·lot 은 그 당사자의 지갑 하나에 붙인다.

downgrade 는 회원 없는 당사자의 신고·쇼츠 권한이 있으면 거부한다(159 에서는 회원 없이 둘 수
없는 기록이다). 그 밖의 회원 없는 당사자 기록은 159 처럼 회원 끈을 비운다.

Revision ID: 160_trade_party
Revises: 159_credit_records_retained
Create Date: 2026-10-30
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "160_trade_party"
down_revision = "159_credit_records_retained"
branch_labels = None
depends_on = None


#: (표, 159 의 칸, 159 의 ondelete). 159 로 되돌릴 때 쓴다.
TRADE = [
    ("payment", "member_id", "SET NULL"),
    ("user_credit", "user_id", "CASCADE"),
    ("credit_history", "member_id", "SET NULL"),
    ("member_product_purchase", "member_id", "SET NULL"),
    ("member_shorts_entitlement", "member_id", "CASCADE"),
    ("member_special_clip_entitlement", "member_id", "SET NULL"),
    ("member_photo_unlock", "member_id", "SET NULL"),
    ("content_report", "member_id", "CASCADE"),
]
WALLET_LINKS = [("credit_history", "user_credit_id"), ("credit_lot", "user_credit_id")]

TOMBSTONE = (
    "member_id IS NULL AND provider IN ('apple', 'google_play') AND status = 'CANCELLED' "
    "AND coalesce(granted_paid_credit, 0) = 0 AND coalesce(granted_bonus_credit, 0) = 0"
)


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


def _drop_fk(table: str, column: str) -> None:
    current = _fk_name(table, column)
    if current is not None:
        op.drop_constraint(current, table, type_="foreignkey")


def _rename_column(table: str, old: str, new: str) -> None:
    op.alter_column(table, old, new_column_name=new, existing_type=sa.BigInteger())
    # 칸 하나짜리 색인 이름(`ix_<표>_<칸>`)도 따라 바꾼다. 여러 칸 색인·제약 이름은 그대로 둔다.
    old_index, new_index = f"ix_{table}_{old}", f"ix_{table}_{new}"
    names = {index["name"] for index in sa.inspect(op.get_bind()).get_indexes(table)}
    if old_index in names:
        op.execute(f'ALTER INDEX "{old_index}" RENAME TO "{new_index}"')


def _new_party(bind) -> int:
    return bind.scalar(sa.text("INSERT INTO party DEFAULT VALUES RETURNING id"))


def upgrade() -> None:
    bind = op.get_bind()
    op.create_table(
        "party",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
    )
    op.create_table(
        "party_contact",
        sa.Column(
            "party_id",
            sa.BigInteger(),
            sa.ForeignKey("party.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("email", sa.String(255)),
        sa.Column(
            "social_accounts",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=False),
    )

    # 회원 번호를 당사자 번호로 옮긴다. 새 번호는 지금까지 발급한 회원 번호 다음부터다.
    bind.execute(sa.text(
        "INSERT INTO party (id, created_at) SELECT id, coalesce(created_at, now()) FROM member"
    ))
    member_seq = bind.scalar(sa.text("SELECT pg_get_serial_sequence('member', 'id')"))
    last_member = bind.scalar(sa.text(f"SELECT last_value FROM {member_seq}")) if member_seq else 0
    bind.execute(sa.text(
        "SELECT setval(pg_get_serial_sequence('party', 'id'), "
        "greatest(:last, (SELECT coalesce(max(id), 0) FROM party), 1))"
    ), {"last": last_member or 0})
    op.execute("ALTER TABLE member ALTER COLUMN id DROP DEFAULT")
    if member_seq:
        op.execute(f"DROP SEQUENCE {member_seq}")
    op.create_foreign_key(
        "member_id_party_fkey", "member", "party", ["id"], ["id"], ondelete="CASCADE"
    )

    # 회원·지갑 끈을 옮기기 전에 옛 FK 를 걷는다. 새 FK 는 칸 이름을 바꾼 뒤 건다.
    for table, column, _ in TRADE:
        _drop_fk(table, column)
    for table, column in WALLET_LINKS:
        _drop_fk(table, column)

    # 묘비는 거래마다 회원 없는 당사자를 받는다.
    for (payment_id,) in bind.execute(sa.text(f"SELECT id FROM payment WHERE {TOMBSTONE}")):
        bind.execute(
            sa.text("UPDATE payment SET member_id = :party WHERE id = :id"),
            {"party": _new_party(bind), "id": payment_id},
        )

    # 나머지 회원 끈이 빈 기록은 「미상」 당사자 하나로 모은다.
    orphans = any(
        bind.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE {column} IS NULL)"))
        for table, column, _ in TRADE
    ) or any(
        bind.scalar(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE {column} IS NULL)"))
        for table, column in WALLET_LINKS
    )
    if orphans:
        unknown = _new_party(bind)
        wallet = bind.scalar(sa.text(
            "INSERT INTO user_credit (user_id, paid_credit, free_credit, total_credit) "
            "SELECT :party, coalesce(sum(remaining_amount) FILTER (WHERE credit_type = 'paid'), 0), "
            "coalesce(sum(remaining_amount) FILTER (WHERE credit_type = 'free'), 0), "
            "coalesce(sum(remaining_amount), 0) FROM credit_lot WHERE user_credit_id IS NULL "
            "RETURNING id"
        ), {"party": unknown})
        for table, column in WALLET_LINKS:
            bind.execute(
                sa.text(f"UPDATE {table} SET {column} = :wallet WHERE {column} IS NULL"),
                {"wallet": wallet},
            )
        for table, column, _ in TRADE:
            bind.execute(
                sa.text(f"UPDATE {table} SET {column} = :party WHERE {column} IS NULL"),
                {"party": unknown},
            )

    for table, column, _ in TRADE:
        _rename_column(table, column, "party_id")
        op.alter_column(table, "party_id", existing_type=sa.BigInteger(), nullable=False)
        op.create_foreign_key(
            f"fk_{table}_party_id", table, "party", ["party_id"], ["id"], ondelete="CASCADE"
        )
    for table, column in WALLET_LINKS:
        op.alter_column(table, column, existing_type=sa.BigInteger(), nullable=False)
        op.create_foreign_key(
            f"{table}_{column}_fkey", table, "user_credit", [column], ["id"], ondelete="CASCADE"
        )

    op.add_column("content_report", sa.Column("resolved_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    bind = op.get_bind()
    for table in ("content_report", "member_shorts_entitlement"):
        kept = bind.scalar(sa.text(
            f"SELECT count(*) FROM {table} t WHERE NOT EXISTS "
            f"(SELECT 1 FROM member m WHERE m.id = t.party_id)"
        ))
        if kept:
            raise RuntimeError(
                f"{table} 에 회원 없는 당사자의 기록이 {kept}개 있다 — 159 는 회원 없이 둘 수 없어 되돌릴 수 없다"
            )

    op.drop_column("content_report", "resolved_at")
    for table, column in WALLET_LINKS:
        _drop_fk(table, column)
        op.alter_column(table, column, existing_type=sa.BigInteger(), nullable=True)
        op.create_foreign_key(
            f"fk_{table}_{column}_retained", table, "user_credit", [column], ["id"],
            ondelete="SET NULL",
        )

    for table, column, ondelete in TRADE:
        _drop_fk(table, "party_id")
        _rename_column(table, "party_id", column)
        if ondelete == "SET NULL":
            op.alter_column(table, column, existing_type=sa.BigInteger(), nullable=True)
    # 회원 없는 당사자의 기록은 159 처럼 회원 끈을 비운다. 그 지갑은 지우고 원장·lot 의 지갑 끈도 비운다.
    for table, column, ondelete in TRADE:
        if ondelete == "SET NULL":
            bind.execute(sa.text(
                f"UPDATE {table} t SET {column} = NULL "
                f"WHERE NOT EXISTS (SELECT 1 FROM member m WHERE m.id = t.{column})"
            ))
    orphan_wallets = "SELECT id FROM user_credit w WHERE NOT EXISTS (SELECT 1 FROM member m WHERE m.id = w.user_id)"
    for table, column in WALLET_LINKS:
        bind.execute(sa.text(f"UPDATE {table} SET {column} = NULL WHERE {column} IN ({orphan_wallets})"))
    bind.execute(sa.text(f"DELETE FROM user_credit WHERE id IN ({orphan_wallets})"))
    for table, column, ondelete in TRADE:
        name = f"fk_{table}_{column}_retained" if ondelete == "SET NULL" else f"{table}_{column}_fkey"
        op.create_foreign_key(name, table, "member", [column], ["id"], ondelete=ondelete)

    op.drop_constraint("member_id_party_fkey", "member", type_="foreignkey")
    op.execute("CREATE SEQUENCE member_id_seq OWNED BY member.id")
    op.execute(
        "SELECT setval('member_id_seq', greatest((SELECT last_value FROM party_id_seq), "
        "(SELECT coalesce(max(id), 0) FROM member), 1))"
    )
    op.execute("ALTER TABLE member ALTER COLUMN id SET DEFAULT nextval('member_id_seq')")
    op.drop_table("party_contact")
    op.drop_table("party")
