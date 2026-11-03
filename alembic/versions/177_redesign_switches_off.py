"""안드로이드 새 화면 스위치를 끈다 — 새 홈·인기 순위·새 쇼츠·바로 재생(2026-11-04 사용자 지시).

1.0.55 이상 빌드를 실제 사용자에게 배포하기 전에, 169·170·175 로 켠 화면 스위치를 되돌린다. 꺼지면
그 빌드도 옛 홈·옛 쇼츠 화면을 그린다. 테스터 목록(`*_member_ids`)은 건드리지 않으므로 목록에 든
회원은 계속 새 화면을 본다. 쇼츠 피드 순서(`shorts.feed_unseen_first`, 172)는 화면이 아니라 모든 앱의
순서라 켜 둔다. 다시 켜려면 downgrade 나 같은 모양의 마이그레이션을 쓴다.

Revision ID: 177_redesign_switches_off
Revises: 176_locale_zh_hk
Create Date: 2026-11-04
"""

import sqlalchemy as sa
from alembic import op


revision = "177_redesign_switches_off"
down_revision = "176_locale_zh_hk"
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
    _set("false")


def downgrade() -> None:
    _set("true")
