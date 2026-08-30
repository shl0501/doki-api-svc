"""Add the final character and chapter identity catalog."""

import sqlalchemy as sa
from alembic import op

revision = "038_character_catalog"
down_revision = "037_chat_stream_operation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 기존 행이 있는 테이블에 NOT NULL을 바로 걸면 NotNullViolation으로 배포가
    # 죽는다(dev에서 실측). nullable로 추가 → 백필 → NOT NULL 순서가 정석이다.
    op.add_column("character", sa.Column("character_uid", sa.Uuid(), nullable=True))
    op.execute("UPDATE character SET character_uid = gen_random_uuid() WHERE character_uid IS NULL")
    op.alter_column("character", "character_uid", nullable=False)
    op.create_unique_constraint("uq_character_uid", "character", ["character_uid"])
    op.create_table(
        "character_chapter",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("chapter_uid", sa.Uuid(), nullable=False),
        sa.Column("character_id", sa.BigInteger(), sa.ForeignKey("character.id", ondelete="CASCADE"), nullable=False),
        sa.Column("number", sa.SmallInteger(), nullable=False),
        sa.Column("chat_chapter_id", sa.String(200)),
        sa.Column("title", sa.String(200)),
        sa.Column("goal", sa.Text()),
        sa.Column("turn_limit", sa.SmallInteger()),
        sa.Column("chat_chapter_revision", sa.String(200)),
        sa.Column("synced_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("chapter_uid", name="uq_character_chapter_uid"),
        sa.UniqueConstraint("character_id", "number", name="uq_character_chapter_number"),
        sa.UniqueConstraint("character_id", "chat_chapter_id", name="uq_character_chapter_chat_id"),
        sa.CheckConstraint("number >= 1", name="ck_character_chapter_number"),
        sa.CheckConstraint("turn_limit IS NULL OR turn_limit >= 1", name="ck_character_chapter_turn_limit"),
    )


def downgrade() -> None:
    op.drop_table("character_chapter")
    op.drop_constraint("uq_character_uid", "character", type_="unique")
    op.drop_column("character", "character_uid")
