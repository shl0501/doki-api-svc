"""숏츠 바로 재생을 켠다(2026-11-03 사용자 지시).

값을 읽는 코드는 안드로이드 1.0.57 이상에만 있어서 그보다 옛 앱·iOS·웹 화면은 그대로다.

Revision ID: 175_shorts_play_first_on
Revises: 174_shorts_play_first_switch
Create Date: 2026-11-03
"""

import sqlalchemy as sa
from alembic import op


revision = "175_shorts_play_first_on"
down_revision = "174_shorts_play_first_switch"
branch_labels = None
depends_on = None

KEY = "android.shorts_play_first_enabled"


def _set(value: str) -> None:
    op.execute(
        sa.text("UPDATE app_config SET value = :value WHERE key = :key").bindparams(value=value, key=KEY)
    )


def upgrade() -> None:
    _set("true")


def downgrade() -> None:
    _set("false")
