"""Reserve the web-call activation revision; the deploy job performs readiness checks.

Activation depends on the live chat-svc catalog. Alembic upgrades also run in
isolated test databases, where that service is unavailable. The one-time data
operation lives in scripts.activate_web_calls and runs after seed during deploy.

Revision ID: 144_activate_web_character_calls
Revises: 143_stage_intro_panel_profile
"""

revision = "144_activate_web_character_calls"
down_revision = "143_stage_intro_panel_profile"
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
