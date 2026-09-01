"""Remove chat slug identity from the API ledger."""

import sqlalchemy as sa
from alembic import op

revision = "040_character_uid_runtime"
down_revision = "039_voice_set"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint(
        "uq_character_chat_character_id", "character", type_="unique"
    )
    op.drop_column("character", "chat_character_id")
    op.drop_constraint(
        "uq_character_chapter_chat_id", "character_chapter", type_="unique"
    )
    op.alter_column(
        "character_chapter",
        "chat_chapter_id",
        new_column_name="chapter_slug",
        existing_type=sa.String(length=200),
        type_=sa.Text(),
        existing_nullable=True,
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE character_chapter
        SET chapter_slug = NULL
        WHERE char_length(chapter_slug) > 200;

        WITH ranked AS (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY character_id, chapter_slug ORDER BY id
                   ) AS duplicate_rank
            FROM character_chapter
            WHERE chapter_slug IS NOT NULL
        )
        UPDATE character_chapter AS chapter
        SET chapter_slug = NULL
        FROM ranked
        WHERE chapter.id = ranked.id AND ranked.duplicate_rank > 1
        """
    )
    op.alter_column(
        "character_chapter",
        "chapter_slug",
        new_column_name="chat_chapter_id",
        existing_type=sa.Text(),
        type_=sa.String(length=200),
        existing_nullable=True,
    )
    op.create_unique_constraint(
        "uq_character_chapter_chat_id",
        "character_chapter",
        ["character_id", "chat_chapter_id"],
    )
    op.add_column(
        "character",
        sa.Column("chat_character_id", sa.String(length=100), nullable=True),
    )
    op.create_unique_constraint(
        "uq_character_chat_character_id", "character", ["chat_character_id"]
    )
