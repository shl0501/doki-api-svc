"""웹툰 스테이지 인트로 패널 + 캐릭터 훅 한 줄.

통화 직전 인트로를 "넘겨 읽는 4장"에서 "독백·사진 패널을 스크롤하는 웹툰"으로
바꾼다. 내용·순서·형식이 전부 행이라 콘텐츠 교체가 DB 만으로 끝난다(앱 재심사 없음).
기존 character_stage_intro_page 는 구버전 앱 폴백으로 당분간 함께 산다.

Revision ID: 088_stage_intro_panels
Revises: 087_member_preferred_locale
Create Date: 2026-09-22
"""

from alembic import op
import sqlalchemy as sa


revision = "088_stage_intro_panels"
down_revision = "087_member_preferred_locale"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "character_stage_intro_panel",
        sa.Column("id", sa.BigInteger(), autoincrement=True, primary_key=True),
        sa.Column(
            "character_stage_id",
            sa.BigInteger(),
            sa.ForeignKey("character_stage.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("panel_no", sa.SmallInteger(), nullable=False),
        sa.Column("panel_type", sa.String(length=20), nullable=False),
        sa.Column("text", sa.Text(), nullable=True),
        sa.Column("image_url", sa.Text(), nullable=True),
        sa.UniqueConstraint("character_stage_id", "panel_no", name="uq_stage_intro_panel"),
        sa.CheckConstraint("panel_no >= 1", name="ck_stage_intro_panel_no"),
        sa.CheckConstraint(
            "panel_type IN ('MONOLOGUE','PHOTO','TRANSITION')",
            name="ck_stage_intro_panel_type",
        ),
        sa.CheckConstraint(
            "(panel_type = 'PHOTO') = (image_url IS NOT NULL)",
            name="ck_stage_intro_panel_image_scope",
        ),
        sa.CheckConstraint(
            "panel_type = 'PHOTO' OR text IS NOT NULL",
            name="ck_stage_intro_panel_text_required",
        ),
    )
    op.create_index(
        "ix_character_stage_intro_panel_character_stage_id",
        "character_stage_intro_panel",
        ["character_stage_id"],
    )
    op.add_column("character", sa.Column("tagline", sa.String(length=200), nullable=True))


def downgrade() -> None:
    op.drop_column("character", "tagline")
    op.drop_index(
        "ix_character_stage_intro_panel_character_stage_id",
        table_name="character_stage_intro_panel",
    )
    op.drop_table("character_stage_intro_panel")
