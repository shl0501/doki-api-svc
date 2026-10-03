"""캐릭터 프로필 카드 — 언어별 신상과 단계별로 열리는 TMI.

`character` 의 신상 컬럼(소개·직업·취미…)은 한국어 한 벌뿐이다. 프로필 카드에 새로
싣는 항목(MBTI·좋아하는 음식·음료·싫어하는 것·데이트 취향·생활 습관·TMI 목록)과
다른 언어의 번역을 이 표에 둔다. 한 캐릭터가 언어마다 한 줄을 갖는다.

- `ko` 줄은 새 항목만 채운다. 이름·소개 같은 기존 항목의 정본은 계속 `character` 다.
- `en`·`ja` 줄은 기존 항목의 번역(`name`·`tagline`·`description`…)도 함께 싣는다.
  비어 있는 칸은 한국어 값으로 떨어진다.
- `tmi_items` 는 `[{"text": "...", "reveal_stage": 1}]`. `reveal_stage` 는 그 TMI 가
  열리는 관계 단계(0=처음부터)다.

Revision ID: 108_character_profile_card
Revises: 107_stage_intro_panel_locale
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "108_character_profile_card"
down_revision = "107_stage_intro_panel_locale"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "character_profile_card",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("character_id", sa.BigInteger(), sa.ForeignKey("character.id", ondelete="CASCADE"), nullable=False),
        sa.Column("locale", sa.String(5), nullable=False, server_default="ko"),
        sa.Column("name", sa.String(255), nullable=True),
        sa.Column("tagline", sa.String(200), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("job", sa.String(100), nullable=True),
        sa.Column("hobby", sa.String(255), nullable=True),
        sa.Column("likes", sa.String(255), nullable=True),
        sa.Column("tmi", sa.Text(), nullable=True),
        sa.Column("mbti", sa.String(4), nullable=True),
        sa.Column("favorite_foods", sa.String(255), nullable=True),
        sa.Column("favorite_drink", sa.String(100), nullable=True),
        sa.Column("dislikes", sa.String(255), nullable=True),
        sa.Column("ideal_date", sa.String(255), nullable=True),
        sa.Column("everyday_habit", sa.String(255), nullable=True),
        sa.Column("tmi_items", postgresql.JSONB(none_as_null=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("character_id", "locale", name="uq_character_profile_card"),
        sa.CheckConstraint("locale IN ('ko','en','ja')", name="ck_character_profile_card_locale"),
    )


def downgrade() -> None:
    op.drop_table("character_profile_card")
