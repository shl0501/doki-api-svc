"""만남 전 이야기 패널에 콘텐츠 언어를 둔다.

패널 한 벌이 언어마다 따로 있다. 지금까지의 행은 전부 한국어(`ko`)다. 같은 단계의
같은 번호가 언어별로 한 줄씩 있을 수 있으므로 유일성 키에 언어를 넣는다.

요청한 언어의 패널이 없는 단계는 서버가 한국어 패널을 준다 — 번역이 덜 된 단계가
빈 화면이 되지 않는다.

Revision ID: 107_stage_intro_panel_locale
Revises: 106_interactive_stage_intro
"""
from alembic import op
import sqlalchemy as sa

revision = "107_stage_intro_panel_locale"
down_revision = "106_interactive_stage_intro"
branch_labels = None
depends_on = None

TABLE = "character_stage_intro_panel"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("locale", sa.String(5), nullable=False, server_default="ko"))
    op.create_check_constraint("ck_stage_intro_panel_locale", TABLE, "locale IN ('ko','en','ja')")
    op.drop_constraint("uq_stage_intro_panel", TABLE, type_="unique")
    op.create_unique_constraint("uq_stage_intro_panel", TABLE, ["character_stage_id", "locale", "panel_no"])


def downgrade() -> None:
    # 번역 행을 조용히 지우지 않는다. 남아 있으면 유일성 키를 되돌릴 수 없다.
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} WHERE locale <> 'ko' LIMIT 1")).first():
        raise RuntimeError("Remove translated intro panels before downgrading the locale column")
    op.drop_constraint("uq_stage_intro_panel", TABLE, type_="unique")
    op.create_unique_constraint("uq_stage_intro_panel", TABLE, ["character_stage_id", "panel_no"])
    op.drop_constraint("ck_stage_intro_panel_locale", TABLE, type_="check")
    op.drop_column(TABLE, "locale")
