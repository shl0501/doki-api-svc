"""Remove redundant account content locale after the Stage B fleet gate.

Keep this revision out of Stage A/B images. All API, worker, seed, batch and
admin readers/writers and rollback images must be Stage B compatible first.
Downgrade projects the current account selection; it does not restore historical
independent content preferences or modify pinned sessions/content tables.

Revision ID: 138_drop_member_content_locale
Revises: 137_media_app_hidden
Create Date: 2026-10-13
"""

import sqlalchemy as sa
from alembic import op

revision = "138_drop_member_content_locale"
down_revision = "137_media_app_hidden"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    # Validate while holding the same lock DROP COLUMN requires. A concurrent
    # legacy writer must not introduce an unconverted row after the check.
    op.execute("LOCK TABLE member IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().exec_driver_sql(
        """
        SELECT EXISTS (
            SELECT 1 FROM member
            WHERE preferred_locale IS NULL AND content_locale <> 'ko'
        )
        """
    ).scalar():
        raise RuntimeError(
            "Unconverted member locales remain; reconcile NULL/non-ko accounts "
            "before dropping member.content_locale"
        )
    op.drop_constraint("ck_member_content_locale", "member", type_="check")
    op.drop_column("member", "content_locale")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '30s'")
    op.add_column("member", sa.Column("content_locale", sa.String(16), nullable=True))
    op.execute(
        """
        UPDATE member
        SET content_locale = CASE preferred_locale
            WHEN 'ko-KR' THEN 'ko'
            WHEN 'en-US' THEN 'en'
            WHEN 'ja-JP' THEN 'ja'
            WHEN 'hi-IN' THEN 'hi'
            ELSE 'ko'
        END
        """
    )
    op.alter_column(
        "member", "content_locale", existing_type=sa.String(16),
        server_default=sa.text("'ko'"), nullable=False,
    )
    op.create_check_constraint(
        "ck_member_content_locale", "member", "content_locale IN ('ko', 'en', 'ja', 'hi')",
    )
