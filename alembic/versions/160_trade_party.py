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
- 나머지(050·159 이후 탈퇴한 회원의 기록)는 **증거가 있는 것끼리만** 한 당사자로 묶는다 — 원장의
  reference(결제·구매·권한·사진)와 lot 이동이 증거다. 증거 없는 기록은 기록마다 당사자 하나를 받고,
  원장·lot 이 있는 당사자는 지갑 하나를 받는다(잔액은 그 lot 만). 서로 다른 사람을 한 당사자로
  합치지 않는다 — 합치면 "한 사람당 가입 보너스 한 번" 같은 유니크가 깨진다(2026-10-30 dev 에서 실제로).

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


#: 원장(credit_history.reference_type)이 가리키는 표 — 같은 사람의 거래라는 증거.
REFERENCES = {
    "payment": "payment",
    "payment_cancel": "payment",
    "product_purchase": "member_product_purchase",
    "product_purchase_refund": "member_product_purchase",
    "special_clip_entitlement": "member_special_clip_entitlement",
    "member_photo_unlock": "member_photo_unlock",
}
#: 거래 표 쪽에서 원장을 가리키는 끈(표, 원장 칸) — 같은 증거의 반대 방향.
LEDGER_LINKS = [
    ("member_product_purchase", "credit_history_id"),
    ("member_special_clip_entitlement", "credit_history_id"),
    ("member_photo_unlock", "credit_history_id"),
]


def _recover_orphans(bind) -> None:
    """회원 끈이 빈 기록을 증거로 묶어 컴포넌트마다 당사자(와 지갑) 하나를 준다."""
    member_column = {table: column for table, column, _ in TRADE}
    parent: dict[tuple[str, int], tuple[str, int]] = {}

    def find(node):
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(a, b):
        if a in parent and b in parent:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[ra] = rb

    for table, column, _ in TRADE:
        for (row_id,) in bind.execute(sa.text(f"SELECT id FROM {table} WHERE {column} IS NULL")):
            parent[(table, row_id)] = (table, row_id)
    for (row_id,) in bind.execute(sa.text("SELECT id FROM credit_lot WHERE user_credit_id IS NULL")):
        parent[("credit_lot", row_id)] = ("credit_lot", row_id)
    if not parent:
        return

    columns = {table: {c["name"] for c in sa.inspect(bind).get_columns(table)} for table, _ in LEDGER_LINKS}
    for history_id, ref_type, ref_id in bind.execute(sa.text(
        "SELECT id, reference_type, reference_id FROM credit_history "
        "WHERE member_id IS NULL AND reference_id IS NOT NULL"
    )):
        if ref_type in REFERENCES:
            union(("credit_history", history_id), (REFERENCES[ref_type], ref_id))
    for table, column in LEDGER_LINKS:
        if column not in columns[table]:
            continue
        for row_id, history_id in bind.execute(sa.text(
            f"SELECT id, {column} FROM {table} WHERE {member_column[table]} IS NULL AND {column} IS NOT NULL"
        )):
            union((table, row_id), ("credit_history", history_id))
    for history_id, lot_id in bind.execute(sa.text(
        "SELECT credit_history_id, credit_lot_id FROM credit_lot_movement"
    )):
        union(("credit_history", history_id), ("credit_lot", lot_id))

    groups: dict[tuple[str, int], list[tuple[str, int]]] = {}
    for node in parent:
        groups.setdefault(find(node), []).append(node)
    for nodes in groups.values():
        party = _new_party(bind)
        lots = [row_id for table, row_id in nodes if table == "credit_lot"]
        histories = [row_id for table, row_id in nodes if table == "credit_history"]
        if lots or histories:
            # 지갑 하나 — 잔액은 이 당사자의 lot 만 센다.
            wallet = bind.scalar(sa.text(
                "INSERT INTO user_credit (user_id, paid_credit, free_credit, total_credit) "
                "SELECT :party, coalesce(sum(remaining_amount) FILTER (WHERE credit_type = 'paid'), 0), "
                "coalesce(sum(remaining_amount) FILTER (WHERE credit_type = 'free'), 0), "
                "coalesce(sum(remaining_amount), 0) FROM credit_lot "
                "WHERE id = ANY(CAST(:lots AS bigint[])) RETURNING id"
            ), {"party": party, "lots": lots})
            bind.execute(sa.text(
                "UPDATE credit_lot SET user_credit_id = :wallet WHERE id = ANY(CAST(:ids AS bigint[]))"
            ), {"wallet": wallet, "ids": lots})
            bind.execute(sa.text(
                "UPDATE credit_history SET user_credit_id = :wallet "
                "WHERE user_credit_id IS NULL AND id = ANY(CAST(:ids AS bigint[]))"
            ), {"wallet": wallet, "ids": histories})
        for table, row_id in nodes:
            if table in member_column:
                bind.execute(
                    sa.text(f"UPDATE {table} SET {member_column[table]} = :party WHERE id = :id"),
                    {"party": party, "id": row_id},
                )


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

    # 나머지 회원 끈이 빈 기록(050·159 이후 탈퇴한 회원의 것)은 **증거가 있는 것끼리만** 한 당사자로
    # 묶는다. 처음(10-30)엔 「미상」 당사자 하나로 모았는데, 서로 다른 사람의 기록이 한 사람으로 합쳐져
    # "한 사람당 가입 보너스 한 번"(uq_credit_history_member_idempotency)이 바로 거부했다 — 제약이 아니라
    # 합치기가 틀린 것이다. 증거는 원장의 reference(결제·구매·권한·사진)와 lot 이동뿐이고, 증거가 없는
    # 기록은 기록마다 당사자 하나를 받는다. 정체성을 지어내지 않는다.
    _recover_orphans(bind)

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
