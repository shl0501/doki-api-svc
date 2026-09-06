"""member_chapter_settlement — 정산 반영 원장 (ADR-0017 4단계)

관계 진행의 정본이 api-svc 로 오면서, chat-svc 가 낸 정산을 **우리가 반영했다**는 사실을
남길 자리가 필요해졌다. 이유는 멱등성이다 — 호감도 누적(`relationship.settle_run`)은
절대값이 아니라 **델타**를 더하므로 같은 정산이 두 번 도착하면 호감도가 두 번 오른다.
지금까지 중복이 막힌 유일한 이유는 `affinity_base` 가 지워진다는 부수효과였지 이벤트를
dedupe 해서가 아니었다. `run_id` UNIQUE 가 그 자리를 대신한다.

부수적으로 이 표가 챕터별 PASS run id 를 남긴다 — playthrough 를 은퇴시킬 때
`carryoverFromRunId` 로 실어 보낼 값의 출처다.

회원 축 데이터라 시드 대상이 아니다.

Revision ID: 055_member_chapter_settlement
Revises: 054_character_chat_enabled
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "055_member_chapter_settlement"
down_revision = "054_character_chat_enabled"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "member_chapter_settlement",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column("chapter_uid", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("run_id", sa.Text(), nullable=False),
        sa.Column("outcome", sa.String(length=8), nullable=False),
        sa.Column("axes", JSONB(), nullable=True),
        sa.Column(
            "applied_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["character_id"], ["character.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", name="uq_member_chapter_settlement_run"),
        sa.CheckConstraint(
            "outcome IN ('PASS','FAIL')",
            name="ck_member_chapter_settlement_outcome",
        ),
    )
    op.create_index(
        "ix_member_chapter_settlement_member_id",
        "member_chapter_settlement",
        ["member_id"],
    )
    op.create_index(
        "idx_member_chapter_settlement_pair",
        "member_chapter_settlement",
        ["member_id", "character_id", "chapter_uid"],
    )


def downgrade() -> None:
    op.drop_index("idx_member_chapter_settlement_pair", table_name="member_chapter_settlement")
    op.drop_index("ix_member_chapter_settlement_member_id", table_name="member_chapter_settlement")
    op.drop_table("member_chapter_settlement")
