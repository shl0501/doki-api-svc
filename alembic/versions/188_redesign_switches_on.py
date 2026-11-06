"""안드로이드 새 화면 스위치를 켠다 — 새 홈·인기 순위·새 쇼츠·바로 재생(2026-11-07 사용자 지시).

177 로 끈 네 스위치를 다시 켠다. Play 스토어 새 스크린샷(새 홈·순위·쇼츠)을 1.0.63 과 함께 심사에
보내면서, 심사원과 실제 사용자가 스크린샷과 같은 화면을 보게 하려는 것이다. 켜지면 이 화면을 가진
빌드(새 홈 10-31·새 쇼츠 11-02 이후)를 쓰는 사용자 전원에게 바로 보인다. 옛 빌드는 키를 모르니 그대로다.
되돌리려면 downgrade(177 과 같은 모양으로 끈다).

Revision ID: 188_redesign_switches_on
Revises: 187_offerwall_tnk_test_user
Create Date: 2026-11-07
"""

import sqlalchemy as sa
from alembic import op


revision = "188_redesign_switches_on"
down_revision = "187_offerwall_tnk_test_user"
branch_labels = None
depends_on = None

KEYS = (
    "android.home_enabled",
    "home.ranking_enabled",
    "android.shorts_v2_enabled",
    "android.shorts_play_first_enabled",
)


def _set(value: str) -> None:
    for key in KEYS:
        op.execute(
            sa.text("UPDATE app_config SET value = :value WHERE key = :key").bindparams(value=value, key=key)
        )


def upgrade() -> None:
    _set("true")


def downgrade() -> None:
    _set("false")
