"""회원과 저작 콘텐츠의 언어 제약에 힌디어를 추가한다.

UI 언어 hi-IN은 114에서 이미 지원한다. 기존 설정과 콘텐츠를 보존하며,
힌디어 설정이나 콘텐츠가 남아 있으면 downgrade를 거절한다.

Revision ID: 125_content_locale_hi
Revises: 124_web_free_limits
Create Date: 2026-10-07
"""

from alembic import op


revision = "125_content_locale_hi"
down_revision = "124_web_free_limits"
branch_labels = None
depends_on = None

CHECKS = (
    ("member", "content_locale", "ck_member_content_locale"),
    ("character_profile_card", "locale", "ck_character_profile_card_locale"),
    ("character_stage_intro_panel", "locale", "ck_stage_intro_panel_locale"),
)


def upgrade() -> None:
    for table, column, constraint in CHECKS:
        op.drop_constraint(constraint, table, type_="check")
        op.create_check_constraint(constraint, table, f"{column} IN ('ko', 'en', 'ja', 'hi')")


def downgrade() -> None:
    # 어느 제약도 바꾸기 전에 모든 표의 힌디어 행을 확인한다.
    bind = op.get_bind()
    for table, column, _ in CHECKS:
        if bind.exec_driver_sql(
            f"SELECT EXISTS (SELECT 1 FROM {table} WHERE {column} = 'hi')"
        ).scalar():
            raise RuntimeError("Hindi content must be migrated before downgrade")
    for table, column, constraint in CHECKS:
        op.drop_constraint(constraint, table, type_="check")
        op.create_check_constraint(constraint, table, f"{column} IN ('ko', 'en', 'ja')")
