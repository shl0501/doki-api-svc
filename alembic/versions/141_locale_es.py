"""계정 언어와 저작 콘텐츠 언어에 스페인어(es-ES / es)를 더한다.

왜: 스페인어 UI 를 연다. 계정 선택(preferred_locale)은 es-ES, 콘텐츠 축(프로필 카드·만남 전
이야기)은 es 다. 회원 표의 content_locale 은 138 에서 지웠으므로 여기 없다. 스페인어 설정이나
콘텐츠가 남아 있으면 downgrade 를 거절한다.

Revision ID: 141_locale_es
Revises: 140_call_aside
Create Date: 2026-10-15
"""

from alembic import op


revision = "141_locale_es"
down_revision = "140_call_aside"
branch_labels = None
depends_on = None

CONTENT_CHECKS = (
    ("character_profile_card", "locale", "ck_character_profile_card_locale"),
    ("character_stage_intro_panel", "locale", "ck_stage_intro_panel_locale"),
)


def upgrade() -> None:
    op.drop_constraint("ck_member_preferred_locale", "member", type_="check")
    op.create_check_constraint(
        "ck_member_preferred_locale",
        "member",
        "preferred_locale IS NULL OR preferred_locale IN ('ko-KR', 'en-US', 'ja-JP', 'hi-IN', 'es-ES')",
    )
    for table, column, constraint in CONTENT_CHECKS:
        op.drop_constraint(constraint, table, type_="check")
        op.create_check_constraint(constraint, table, f"{column} IN ('ko', 'en', 'ja', 'hi', 'es')")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.exec_driver_sql("SELECT EXISTS (SELECT 1 FROM member WHERE preferred_locale = 'es-ES')").scalar():
        raise RuntimeError("es-ES preferences must be migrated before downgrade")
    for table, column, _ in CONTENT_CHECKS:
        if bind.exec_driver_sql(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE {column} = 'es')").scalar():
            raise RuntimeError("Spanish content must be migrated before downgrade")
    op.drop_constraint("ck_member_preferred_locale", "member", type_="check")
    op.create_check_constraint(
        "ck_member_preferred_locale",
        "member",
        "preferred_locale IS NULL OR preferred_locale IN ('ko-KR', 'en-US', 'ja-JP', 'hi-IN')",
    )
    for table, column, constraint in CONTENT_CHECKS:
        op.drop_constraint(constraint, table, type_="check")
        op.create_check_constraint(constraint, table, f"{column} IN ('ko', 'en', 'ja', 'hi')")
