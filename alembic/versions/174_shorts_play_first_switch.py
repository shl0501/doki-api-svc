"""숏츠 바로 재생 스위치를 꺼진 채로 넣는다.

`android.shorts_play_first_enabled`(공개): 숏츠 탭을 누르면 바로 한 편을 재생하고 목록은 따로 연다.
`android.shorts_play_first_member_ids`(비공개): 꺼져 있어도 먼저 보여 줄 테스터. downgrade 는 두 행을 지운다.

Revision ID: 174_shorts_play_first_switch
Revises: 173_second_home_banner
Create Date: 2026-11-03
"""

import sqlalchemy as sa
from alembic import op


revision = "174_shorts_play_first_switch"
down_revision = "173_second_home_banner"
branch_labels = None
depends_on = None

ROWS = (
    ("android.shorts_play_first_enabled", "false", True, "숏츠 탭을 누르면 바로 한 편을 재생하고 목록은 따로 연다. false 면 지금처럼 목록부터"),
    ("android.shorts_play_first_member_ids", "", False, "android.shorts_play_first_enabled 가 꺼져 있어도 먼저 보여 줄 테스터 회원 id(쉼표 구분)"),
)


def upgrade() -> None:
    table = sa.table(
        "app_config",
        sa.column("key", sa.String),
        sa.column("value", sa.Text),
        sa.column("is_public", sa.Boolean),
        sa.column("description", sa.Text),
    )
    conn = op.get_bind()
    for key, value, public, description in ROWS:
        if conn.execute(sa.text("SELECT 1 FROM app_config WHERE key = :key"), {"key": key}).first() is None:
            op.bulk_insert(table, [{"key": key, "value": value, "is_public": public, "description": description}])


def downgrade() -> None:
    for key, *_ in ROWS:
        op.execute(sa.text("DELETE FROM app_config WHERE key = :key").bindparams(key=key))
