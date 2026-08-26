"""relationship stage on member_character + mission result on video_chatting

회원↔캐릭터마다 관계 진행 단계를 저장한다(ADR-0015). 지금까지는 iOS 가 캐릭터 id 로
하드코딩한 상수를 써서 모든 사용자가 같은 단계를 봤다.

Revision ID: 026_relationship_stage
Revises: 025_character_stage
"""

from alembic import op
import sqlalchemy as sa

revision = "026_relationship_stage"
down_revision = "025_character_stage"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "member_character",
        sa.Column("stage", sa.SmallInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        "member_character",
        sa.Column("stage_updated_at", sa.DateTime(timezone=True), nullable=True),
    )

    # 중복 쌍이 있으면 UNIQUE 를 못 건다. 진행 상태가 두 벌이 되는 걸 막는 제약이라
    # 먼저 정리한다 — 가장 오래된(id 가 작은) 행만 남긴다. 딸린 방·통화가 그쪽을
    # 참조할 가능성이 높다.
    op.execute(
        """
        DELETE FROM member_character a
        USING member_character b
        WHERE a.member_id = b.member_id
          AND a.character_id = b.character_id
          AND a.id > b.id
        """
    )
    op.create_unique_constraint(
        "uq_member_character_pair", "member_character", ["member_id", "character_id"]
    )

    op.add_column("video_chatting", sa.Column("mission_stage", sa.SmallInteger(), nullable=True))
    op.add_column("video_chatting", sa.Column("mission_cleared", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("video_chatting", "mission_cleared")
    op.drop_column("video_chatting", "mission_stage")
    op.drop_constraint("uq_member_character_pair", "member_character", type_="unique")
    op.drop_column("member_character", "stage_updated_at")
    op.drop_column("member_character", "stage")
