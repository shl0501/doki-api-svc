"""앱 사전신청과 그 창에서만 파는 특가 상품.

세 가지를 넣는다.

- `credit_package.offer_code`: 비어 있으면 상시 상품, 값이 있으면 그 이름의 특가 창
  전용이다. 상시 가격표에는 나오지 않는다.
- `app_preregistration`: 출시 알림을 받겠다고 남긴 연락처.
- 특가 상품 네 줄과 스위치 `promo.preregister.enabled`.
- 사전신청 보너스 수량 `promo.preregister.bonus_credits`.

**스위치는 꺼진 채로 넣는다.** 가격은 운영자가 정하는 값이고 여기 넣는 네 줄은 출발점일
뿐이다. 운영자가 값을 확인하고 스위치를 켜기 전에는 창도 결제도 열리지 않는다.

상품 id 를 101~104 로 고정한 이유: 기존 행은 시드가 id 를 직접 넣어서 시퀀스가 그 뒤를
따라오지 않았을 수 있다. 자동 증가에 맡기면 이미 있는 id 와 부딪힌다.

Revision ID: 100_preregister_offer
Revises: 099_app_config_settings_store
Create Date: 2026-09-30
"""

import sqlalchemy as sa
from alembic import op


revision = "100_preregister_offer"
down_revision = "099_app_config_settings_store"
branch_labels = None
depends_on = None


OFFER_CODE = "preregister"
SWITCH_KEY = "promo.preregister.enabled"
SWITCH_DESCRIPTION = (
    "앱 사전신청 창과 그 창의 특가 상품을 연다. false 면 창도 결제도 닫힌다"
)
BONUS_KEY = "promo.preregister.bonus_credits"
BONUS_DESCRIPTION = (
    "휴대폰 번호로 사전신청하고 그 번호로 본인인증한 회원에게 주는 무료 크레딧. 0 이면 주지 않는다"
)
# 출발값. 운영자가 스위치를 켜기 전에 확인하고 고친다.
BONUS_CREDITS = "30"

# (id, 유료 크레딧, 보너스 크레딧, 가격)
OFFER_PACKAGES = [
    (101, 300, 30, 2500),
    (102, 550, 80, 4500),
    (103, 1200, 200, 9500),
    (104, 2500, 500, 18900),
]


def upgrade() -> None:
    op.add_column(
        "credit_package", sa.Column("offer_code", sa.String(length=40), nullable=True)
    )
    op.create_index(
        "ix_credit_package_offer_code", "credit_package", ["offer_code"], unique=False
    )

    op.create_table(
        "app_preregistration",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("contact", sa.String(length=200), nullable=False),
        sa.Column(
            "member_id",
            sa.BigInteger(),
            sa.ForeignKey("member.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("locale", sa.String(length=10), nullable=True),
        sa.Column("privacy_agreed", sa.Boolean(), nullable=False),
        sa.Column(
            "marketing_agreed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("contact_phone", sa.String(length=20), nullable=True),
        sa.Column("bonus_credits", sa.Integer(), nullable=True),
        sa.Column(
            "bonus_member_id",
            sa.BigInteger(),
            sa.ForeignKey("member.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("bonus_granted_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_app_preregistration_contact", "app_preregistration", ["contact"], unique=False
    )
    op.create_index(
        "ix_app_preregistration_contact_phone",
        "app_preregistration",
        ["contact_phone"],
        unique=False,
    )
    op.create_index(
        "uq_app_preregistration_bonus_member",
        "app_preregistration",
        ["bonus_member_id"],
        unique=True,
    )

    bind = op.get_bind()
    for package_id, paid, bonus, price in OFFER_PACKAGES:
        # 이미 그 id 를 누가 쓰고 있으면 건드리지 않는다. 남의 상품을 특가로 바꾸면 안 된다.
        bind.execute(
            sa.text(
                "INSERT INTO credit_package (id, paid_credit, bonus_credit, price, offer_code) "
                "VALUES (:id, :paid, :bonus, :price, :code) "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {
                "id": package_id,
                "paid": paid,
                "bonus": bonus,
                "price": price,
                "code": OFFER_CODE,
            },
        )

    bind.execute(
        sa.text(
            "INSERT INTO app_config (key, value, is_public, description) "
            "VALUES (:key, 'false', :is_public, :description) "
            "ON CONFLICT (key) DO NOTHING"
        ),
        {"key": SWITCH_KEY, "is_public": True, "description": SWITCH_DESCRIPTION},
    )
    bind.execute(
        sa.text(
            "INSERT INTO app_config (key, value, is_public, description) "
            "VALUES (:key, :value, :is_public, :description) "
            "ON CONFLICT (key) DO NOTHING"
        ),
        {
            "key": BONUS_KEY,
            "value": BONUS_CREDITS,
            "is_public": True,
            "description": BONUS_DESCRIPTION,
        },
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("DELETE FROM app_config WHERE key = :key"), {"key": SWITCH_KEY})
    bind.execute(sa.text("DELETE FROM app_config WHERE key = :key"), {"key": BONUS_KEY})
    # 결제가 걸린 상품은 지우지 않는다. 주문 기록이 가리키는 행이다.
    bind.execute(
        sa.text(
            "DELETE FROM credit_package WHERE offer_code = :code "
            "AND NOT EXISTS (SELECT 1 FROM payment WHERE payment.credit_package_id = credit_package.id)"
        ),
        {"code": OFFER_CODE},
    )
    op.drop_index("uq_app_preregistration_bonus_member", table_name="app_preregistration")
    op.drop_index("ix_app_preregistration_contact_phone", table_name="app_preregistration")
    op.drop_index("ix_app_preregistration_contact", table_name="app_preregistration")
    op.drop_table("app_preregistration")
    op.drop_index("ix_credit_package_offer_code", table_name="credit_package")
    op.drop_column("credit_package", "offer_code")
