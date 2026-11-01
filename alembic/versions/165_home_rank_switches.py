"""Add the home ranking / daily-meet switches — 홈 순위와 오늘의 만남.

표는 만들지 않는다. 순위는 통화 기록(`video_chatting.started_at`)으로 그때그때 센다.

- `home.ranking_enabled`(비공개, "false"): `GET /characters?sort=popular` 에 이번 주 순위·변동을 싣는다.
- `home.daily_meet_enabled`(비공개, "false"): `GET /home/banners` 에 '오늘의 만남' 한 장을 끼운다.
- `home.daily_meet_ids`(비공개, ""): 오늘의 만남으로 돌릴 캐릭터. 비우면 목록에 오르는 캐릭터 전부.

모두 꺼진 채 들어간다. downgrade 는 세 행을 지운다.

Revision ID: 165_home_rank_switches
Revises: 164_hide_photo_shorts_posts
Create Date: 2026-11-02
"""

import sqlalchemy as sa
from alembic import op


revision = "165_home_rank_switches"
down_revision = "164_hide_photo_shorts_posts"
branch_labels = None
depends_on = None

# (key, value, is_public, description) — 설명은 app/services/app_settings.py 선언과 같다.
SETTINGS = [
    (
        "home.ranking_enabled",
        "false",
        False,
        "홈 캐릭터 목록 인기순에 이번 주 순위·변동을 싣는다. false 면 순위 없이 지금 순서",
    ),
    (
        "home.daily_meet_enabled",
        "false",
        False,
        "홈 배너에 '오늘의 만남' 한 장을 끼운다(매일 한 명씩 돌아감). false 면 넣지 않음",
    ),
    (
        "home.daily_meet_ids",
        "",
        False,
        "오늘의 만남으로 돌릴 캐릭터 id(쉼표 구분). 비우면 목록에 오르는 캐릭터 전부",
    ),
]


def upgrade() -> None:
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
