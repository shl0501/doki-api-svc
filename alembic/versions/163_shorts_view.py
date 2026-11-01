"""Add shorts_view and the shorts feed / tester switches — 안 본 쇼츠 먼저.

- `shorts_view`: 회원이 쇼츠를 펼쳐 본 기록(회원·편마다 한 행). 앱이 `POST /shorts/{id}/view` 로 남긴다.
- `shorts.feed_unseen_first`(비공개, "false"): 앱 전체 쇼츠 피드를 안 본 편 먼저로 줄 세운다.
- `android.shorts_v2_enabled`(공개, "false"): 안드로이드 쇼츠 개편 화면 스위치.
- `android.shorts_v2_member_ids`·`android.home_member_ids`(비공개, ""): 스위치가 꺼져 있어도
  먼저 보여 줄 테스터 회원 id. `GET /app/config` 가 그 회원에게만 스위치를 "true" 로 준다.

모두 꺼진 채로 들어간다 — 이 마이그레이션만으로는 누구의 화면도 순서도 바뀌지 않는다.
downgrade 는 표와 네 설정 행을 지운다.

Revision ID: 163_shorts_view
Revises: 162_payment_provider_call_only
Create Date: 2026-11-02
"""

import sqlalchemy as sa
from alembic import op


revision = "163_shorts_view"
down_revision = "162_payment_provider_call_only"
branch_labels = None
depends_on = None

# (key, value, is_public, description) — 설명은 app/services/app_settings.py 선언과 같다.
SETTINGS = [
    (
        "android.home_member_ids",
        "",
        False,
        "android.home_enabled 가 꺼져 있어도 홈을 먼저 보여 줄 테스터 회원 id(쉼표 구분)",
    ),
    (
        "android.shorts_v2_enabled",
        "false",
        True,
        "안드로이드 쇼츠 목록·재생 개편 화면을 연다. false 면 지금 쇼츠 화면",
    ),
    (
        "android.shorts_v2_member_ids",
        "",
        False,
        "android.shorts_v2_enabled 가 꺼져 있어도 새 쇼츠 화면을 먼저 보여 줄 테스터 회원 id(쉼표 구분)",
    ),
    (
        "shorts.feed_unseen_first",
        "false",
        False,
        "앱 전체 쇼츠 피드를 안 본 편 먼저(캐릭터 번갈아·최신순), 본 편은 맨 아래로. false 면 최신순",
    ),
]


def upgrade() -> None:
    op.create_table(
        "shorts_view",
        sa.Column(
            "member_id",
            sa.BigInteger(),
            sa.ForeignKey("member.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "shorts_id",
            sa.BigInteger(),
            sa.ForeignKey("shorts.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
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
    # contract-step: downgrade 에서만 지운다. 표는 이 리비전이 만든 것이라 162 이전 이미지는 읽지 않는다.
    op.drop_table("shorts_view")
