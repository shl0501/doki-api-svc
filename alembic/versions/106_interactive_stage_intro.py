"""Interactive pre-meeting messages, reply choices and arrival.

Revision ID: 106_interactive_stage_intro
Revises: 105_dev_video_parity
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "106_interactive_stage_intro"
down_revision = "105_dev_video_parity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("character_stage_intro_panel", sa.Column("presentation", postgresql.JSONB(none_as_null=True), nullable=True))
    op.add_column("character_stage_intro_panel", sa.Column("choices", postgresql.JSONB(none_as_null=True), nullable=True))
    op.add_column("character_stage_intro_panel", sa.Column("label", sa.String(200), nullable=True))
    op.add_column("character_stage_intro_panel", sa.Column("action_text", sa.String(100), nullable=True))
    op.drop_constraint("ck_stage_intro_panel_type", "character_stage_intro_panel", type_="check")
    op.create_check_constraint("ck_stage_intro_panel_type", "character_stage_intro_panel", "panel_type IN ('MONOLOGUE','PHOTO','TRANSITION','MESSAGE','CHOICE','ARRIVAL')")
    op.create_check_constraint("ck_stage_intro_panel_choices_scope", "character_stage_intro_panel", "(panel_type = 'CHOICE') = (choices IS NOT NULL)")
    op.create_check_constraint("ck_stage_intro_panel_action_scope", "character_stage_intro_panel", "(panel_type = 'ARRIVAL') = (action_text IS NOT NULL)")


def downgrade() -> None:
    # 기존 문구·패널을 임의 삭제하거나 독백으로 바꾸지 않는다.
    if op.get_bind().execute(sa.text("SELECT 1 FROM character_stage_intro_panel WHERE panel_type IN ('MESSAGE','CHOICE','ARRIVAL') OR presentation IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("Restore the legacy intro content before downgrading interactive stage intros")
    op.drop_constraint("ck_stage_intro_panel_action_scope", "character_stage_intro_panel", type_="check")
    op.drop_constraint("ck_stage_intro_panel_choices_scope", "character_stage_intro_panel", type_="check")
    op.drop_constraint("ck_stage_intro_panel_type", "character_stage_intro_panel", type_="check")
    op.create_check_constraint("ck_stage_intro_panel_type", "character_stage_intro_panel", "panel_type IN ('MONOLOGUE','PHOTO','TRANSITION')")
    op.drop_column("character_stage_intro_panel", "action_text")
    op.drop_column("character_stage_intro_panel", "label")
    op.drop_column("character_stage_intro_panel", "choices")
    op.drop_column("character_stage_intro_panel", "presentation")
