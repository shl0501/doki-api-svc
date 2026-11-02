"""새 쇼츠 화면 스위치를 켠다(2026-11-03 사용자 지시).

값을 읽는 코드는 안드로이드 1.0.55 이상에만 있어서 1.0.53 이하 앱·iOS·웹 화면은 그대로다.
순서를 바꾸는 `shorts.feed_unseen_first` 는 기존 앱에도 적용되므로 켜지 않는다.

Revision ID: 170_shorts_v2_switch_on
Revises: 169_home_switch_on
Create Date: 2026-11-03
"""

import sqlalchemy as sa
from alembic import op


revision = "170_shorts_v2_switch_on"
down_revision = "169_home_switch_on"
branch_labels = None
depends_on = None

KEY = "android.shorts_v2_enabled"


def _set(value: str) -> None:
    op.execute(
        sa.text("UPDATE app_config SET value = :value WHERE key = :key").bindparams(value=value, key=KEY)
    )


def upgrade() -> None:
    _set("true")


def downgrade() -> None:
    _set("false")
