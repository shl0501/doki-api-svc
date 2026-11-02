"""새 홈과 인기 순위 스위치를 켠다(2026-11-03 사용자 지시).

운영 토큰 없이 PR 머지만으로 켠다. 값을 읽는 코드는 안드로이드 1.0.55 이상에만 있어서,
1.0.53 이하 앱·iOS·웹 화면은 그대로다. 끄려면 downgrade 나 같은 모양의 마이그레이션을 쓴다.

Revision ID: 169_home_switch_on
Revises: 168_ui_copy
Create Date: 2026-11-03
"""

import sqlalchemy as sa
from alembic import op


revision = "169_home_switch_on"
down_revision = "168_ui_copy"
branch_labels = None
depends_on = None

KEYS = ("android.home_enabled", "home.ranking_enabled")


def _set(value: str) -> None:
    for key in KEYS:
        op.execute(
            sa.text("UPDATE app_config SET value = :value WHERE key = :key").bindparams(value=value, key=key)
        )


def upgrade() -> None:
    _set("true")


def downgrade() -> None:
    _set("false")
