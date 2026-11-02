"""Add ui.copy — 화면 문구표.

앱 화면 글자를 심사 없이 바꾸려고 둔다. 열쇠는 앱 코드의 한국어 원문, 값은 언어별 문구.
비어 있는 채("{}")로 들어간다 — 이 마이그레이션만으로는 어떤 글자도 바뀌지 않는다.
downgrade 는 행을 지운다.

Revision ID: 168_ui_copy
Revises: 167_finalization_failure_cap
Create Date: 2026-11-02
"""

import sqlalchemy as sa
from alembic import op


revision = "168_ui_copy"
down_revision = "167_finalization_failure_cap"
branch_labels = None
depends_on = None

KEY = "ui.copy"
DESCRIPTION = '화면 문구 덮어쓰기(JSON). {"<앱의 한국어 원문>": {"ko": "...", "en": "...", "ja": "...", "hi": "...", "es": "..."}}. 비면 앱 문구 그대로'


def upgrade() -> None:
    conn = op.get_bind()
    exists = conn.execute(sa.text("SELECT 1 FROM app_config WHERE key = :key"), {"key": KEY}).first()
    if exists is None:
        conn.execute(
            sa.text(
                "INSERT INTO app_config (key, value, is_public, description) "
                "VALUES (:key, :value, :public, :description)"
            ),
            {"key": KEY, "value": "{}", "public": True, "description": DESCRIPTION},
        )


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM app_config WHERE key = :key"), {"key": KEY})
