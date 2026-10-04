"""유이·정다은을 내린다 — 목록·탐색·숏츠 어디에도 나오지 않게.

사용자가 2026-10-05 두 캐릭터를 안 나오게 하라고 했다. `is_active` 만 끈다. 게시물·숏츠·
통화 영상·회원 기록은 지우지 않으므로, 다시 켜면(되돌리면) 그대로 돌아온다. 시드 번들에서도
두 캐릭터는 원래 꺼져 있다 — 새 환경과 같은 상태로 맞춘다. 그 캐릭터가 없는 환경에서는
아무것도 하지 않는다.

Revision ID: 113_hide_yui_and_daeun
Revises: 112_rename_chaerin_to_gyuri
"""

from alembic import op

revision = "113_hide_yui_and_daeun"
down_revision = "112_rename_chaerin_to_gyuri"
branch_labels = None
depends_on = None

HANDLES = "('yui', 'daeun')"


def upgrade() -> None:
    op.execute(f"UPDATE character SET is_active = false WHERE handle IN {HANDLES}")


def downgrade() -> None:
    op.execute(f"UPDATE character SET is_active = true WHERE handle IN {HANDLES}")
