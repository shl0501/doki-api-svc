"""쇼츠 피드를 안 본 편 먼저로 바꾼다(2026-11-03 사용자 지시).

웹을 뺀 앱 전체 피드에 적용된다. 시청 기록을 보내는 앱은 본 편이 맨 아래로 내려가고, 기록을 보내지
않는 옛 앱은 캐릭터가 번갈아 나오는 순서로만 바뀐다. 캐릭터별 목록·웹 순서는 그대로다.

Revision ID: 172_shorts_unseen_first_on
Revises: 171_first_home_banner
Create Date: 2026-11-03
"""

import sqlalchemy as sa
from alembic import op


revision = "172_shorts_unseen_first_on"
down_revision = "171_first_home_banner"
branch_labels = None
depends_on = None

KEY = "shorts.feed_unseen_first"


def _set(value: str) -> None:
    op.execute(
        sa.text("UPDATE app_config SET value = :value WHERE key = :key").bindparams(value=value, key=KEY)
    )


def upgrade() -> None:
    _set("true")


def downgrade() -> None:
    _set("false")
