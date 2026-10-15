"""사진 패널에 그녀의 프로필(이름·상태 메시지)을 붙인다.

PHOTO 패널이 메신저 프로필 사진일 때 `profile = {"name": str, "status": str | null}` 을
싣는다. 채팅방 모드의 앱은 이 사진을 프로필 원형을 눌러 여는 화면으로 그리고, 모르는
필드를 무시하는 옛 앱에는 평범한 장면 사진으로 보인다. 다른 패널 종류에는 붙일 수 없다.

Revision ID: 143_stage_intro_panel_profile
Revises: 142_action_categories_es
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "143_stage_intro_panel_profile"
down_revision = "142_action_categories_es"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("character_stage_intro_panel", sa.Column("profile", postgresql.JSONB(none_as_null=True), nullable=True))
    op.create_check_constraint(
        "ck_stage_intro_panel_profile_scope",
        "character_stage_intro_panel",
        "profile IS NULL OR panel_type = 'PHOTO'",
    )


def downgrade() -> None:
    # 저작한 프로필 문구를 말없이 버리지 않는다. 먼저 이야기 묶음에서 profile 을 빼고 다시 적용한다.
    if op.get_bind().execute(sa.text("SELECT 1 FROM character_stage_intro_panel WHERE profile IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Remove stage intro photo profiles before downgrading")
    op.drop_constraint("ck_stage_intro_panel_profile_scope", "character_stage_intro_panel", type_="check")
    op.drop_column("character_stage_intro_panel", "profile")
