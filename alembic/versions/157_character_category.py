"""Add character_category / character_category_member — 홈 '캐릭터 소개' 칩.

칩(남자·여자·애니·기타)을 앱에 박지 않고 행으로 둔다. 칩을 더하거나 이름·순서를 바꾸는
일이 앱 심사 없이 운영 API(`PUT /api/v1/admin/content/categories/{key}`)로 끝나게 하려는
것이다. 한 캐릭터가 여러 칩에 들 수 있어 연결 표로 뺐다.

처음 네 칩을 넣고, 성별(`character.gender`)이 적힌 캐릭터만 남자·여자에 넣는다. 애니·기타와
성별이 빈 캐릭터는 운영자가 넣는다 — 추측해서 넣으면 틀린 칩에 나온다.

downgrade 는 두 표를 지운다. 앱은 칩 목록이 비면 칩 줄을 그리지 않는다.

Revision ID: 157_character_category
Revises: 156_payment_prepare_entry
Create Date: 2026-10-29
"""

import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "157_character_category"
down_revision = "156_payment_prepare_entry"
branch_labels = None
depends_on = None

_LABELS = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")

SEED = [
    ("male", 10, {"ko": "남자", "en": "Male", "ja": "男性", "hi": "पुरुष", "es": "Hombres"}),
    ("female", 20, {"ko": "여자", "en": "Female", "ja": "女性", "hi": "महिला", "es": "Mujeres"}),
    ("anime", 30, {"ko": "애니", "en": "Anime", "ja": "アニメ", "hi": "एनीमे", "es": "Anime"}),
    ("other", 40, {"ko": "기타", "en": "Other", "ja": "その他", "hi": "अन्य", "es": "Otros"}),
]
GENDER = {
    "male": ("남성", "남자", "male", "m"),
    "female": ("여성", "여자", "female", "f"),
}


def upgrade() -> None:
    op.create_table(
        "character_category",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(length=50), nullable=False, unique=True),
        sa.Column("labels", _LABELS, nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_table(
        "character_category_member",
        sa.Column(
            "category_id", sa.BigInteger(),
            sa.ForeignKey("character_category.id", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column(
            "character_id", sa.BigInteger(),
            sa.ForeignKey("character.id", ondelete="CASCADE"), primary_key=True,
        ),
    )
    op.create_index(
        "ix_character_category_member_character_id", "character_category_member", ["character_id"]
    )
    # 상수만 넣으므로 SQL 문자열로 쓴다 — `--sql` 오프라인 렌더에서도 그대로 나온다.
    for key, order, labels in SEED:
        op.execute(
            sa.text(
                "INSERT INTO character_category (key, labels, sort_order, is_active) "
                "VALUES (:key, CAST(:labels AS JSONB), :sort_order, true)"
            ).bindparams(key=key, labels=json.dumps(labels, ensure_ascii=False), sort_order=order)
        )
    for key, values in GENDER.items():
        listed = ", ".join(f"'{v}'" for v in values)
        op.execute(
            sa.text(
                "INSERT INTO character_category_member (category_id, character_id) "
                "SELECT cc.id, c.id FROM character c, character_category cc "
                f"WHERE cc.key = :key AND lower(trim(c.gender)) IN ({listed})"
            ).bindparams(key=key)
        )


def downgrade() -> None:
    op.drop_index("ix_character_category_member_character_id", table_name="character_category_member")
    op.drop_table("character_category_member")
    op.drop_table("character_category")
