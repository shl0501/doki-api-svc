"""Add home_banner and the home tab settings — 안드로이드 홈 탭.

- `home_banner`: 홈 맨 위 배너. 글자(언어별)·그림·누르면 갈 곳·기간을 행으로 둔다.
  배너는 넣지 않는다 — 운영 API(`POST /api/v1/admin/content/banners`)로 넣는다.
- `android.home_enabled`(공개, "false"): 앱이 읽는 스위치. 켜기 전까지 안드로이드는 지금처럼
  탐색이 첫 탭이다.
- `home.new_character_ids`(비공개, ""): 캐릭터 카드에 NEW 딱지를 달 id.

downgrade 는 표와 두 설정 행을 지운다.

Revision ID: 158_home_banner
Revises: 157_character_category
Create Date: 2026-10-29
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "158_home_banner"
down_revision = "157_character_category"
branch_labels = None
depends_on = None

# (key, value, is_public, description) — 설명은 app/services/app_settings.py 선언과 같다.
SETTINGS = [
    (
        "android.home_enabled",
        "false",
        True,
        "안드로이드 첫 탭을 홈(배너·캐릭터 소개)으로 바꾼다. false 면 지금처럼 탐색이 첫 탭",
    ),
    (
        "home.new_character_ids",
        "",
        False,
        "홈 캐릭터 소개에서 NEW 딱지를 달 캐릭터 id(쉼표 구분). 비우면 딱지 없음",
    ),
]


def upgrade() -> None:
    op.create_table(
        "home_banner",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("texts", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False),
        sa.Column("image_url", sa.Text(), nullable=True),
        sa.Column("link_type", sa.String(length=30), nullable=False, server_default="none"),
        sa.Column("link_value", sa.Text(), nullable=True),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    table = sa.table(
        "app_config",
        sa.column("key", sa.String),
        sa.column("value", sa.Text),
        sa.column("is_public", sa.Boolean),
        sa.column("description", sa.Text),
    )
    conn = op.get_bind()
    existing = {row[0] for row in conn.execute(sa.text("SELECT key FROM app_config"))}
    rows = [
        {"key": key, "value": value, "is_public": public, "description": description}
        for key, value, public, description in SETTINGS
        if key not in existing
    ]
    if rows:
        op.bulk_insert(table, rows)


def downgrade() -> None:
    conn = op.get_bind()
    for key, *_ in SETTINGS:
        conn.execute(sa.text("DELETE FROM app_config WHERE key = :key"), {"key": key})
    op.drop_table("home_banner")
