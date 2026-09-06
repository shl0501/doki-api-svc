"""Add mode and entry stage to the character chapter ledger."""

import sqlalchemy as sa
from alembic import op

revision = "052_character_chapter_mode"
down_revision = "052_chatting_history_occurred_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "character_chapter", sa.Column("mode", sa.String(20), nullable=True)
    )
    op.add_column(
        "character_chapter",
        sa.Column("entry_stage", sa.String(20), nullable=True),
    )
    op.execute(
        """
        UPDATE character_chapter
        SET mode = CASE WHEN number <= 3 THEN 'CHAPTER' ELSE 'FREE_CHAT' END,
            entry_stage = CASE number
              WHEN 1 THEN 'STRANGER'
              WHEN 2 THEN 'ACQUAINTANCE'
              WHEN 3 THEN 'FLIRTING'
              ELSE 'DATING'
            END
        """
    )
    op.execute(
        """
        UPDATE character_chapter
        SET turn_limit = 10
        WHERE number BETWEEN 1 AND 3
          AND turn_limit IS NULL
        """
    )
    op.alter_column("character_chapter", "mode", nullable=False)
    op.alter_column("character_chapter", "entry_stage", nullable=False)
    op.create_check_constraint(
        "ck_character_chapter_mode",
        "character_chapter",
        "mode IN ('CHAPTER', 'FREE_CHAT')",
    )
    op.create_check_constraint(
        "ck_character_chapter_entry_stage",
        "character_chapter",
        "entry_stage IN ('STRANGER', 'ACQUAINTANCE', 'FLIRTING', 'DATING')",
    )
    op.create_check_constraint(
        "ck_character_chapter_mode_contract",
        "character_chapter",
        """
        (
          mode = 'CHAPTER'
          AND number BETWEEN 1 AND 3
          AND turn_limit IS NOT NULL
          AND (
            (number = 1 AND entry_stage = 'STRANGER') OR
            (number = 2 AND entry_stage = 'ACQUAINTANCE') OR
            (number = 3 AND entry_stage = 'FLIRTING')
          )
        ) OR (
          mode = 'FREE_CHAT'
          AND number >= 4
          AND entry_stage = 'DATING'
          AND turn_limit IS NULL
        )
        """,
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_character_chapter_mode_contract",
        "character_chapter",
        type_="check",
    )
    op.drop_constraint(
        "ck_character_chapter_entry_stage",
        "character_chapter",
        type_="check",
    )
    op.drop_constraint(
        "ck_character_chapter_mode",
        "character_chapter",
        type_="check",
    )
    op.drop_column("character_chapter", "entry_stage")
    op.drop_column("character_chapter", "mode")
