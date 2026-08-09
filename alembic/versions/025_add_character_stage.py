"""add character_stage table and stage_id FKs

Revision ID: 025_character_stage
Revises: 024_media_stage
Create Date: 2026-08-10

단계(stage)를 정수 값이 아니라 행으로 승격한다.

지금까지 stage는 character_clip.stage · character_media.stage 두 곳에 흩어진 정수였다.
그래서 단계 자체에 대해 말할 자리가 없었다 — 단계의 이름도, 의상·장소도, 해제 조건도,
"이건 관계 단계가 아니라 특전 모드다" 같은 성격도 저장할 데가 없어 파이썬 상수와 주석에
남았다. 단계를 하나 늘리려면 코드의 ClipStage.MAX를 고쳐야 했다.

character_stage를 두면 단계는 캐릭터에 딸린 행이 된다. 추가는 INSERT이고, 성격은 kind
컬럼이 말하며, 캐릭터마다 단계 구성이 달라도 된다.

이 마이그레이션은 더하기만 한다. 기존 정수 stage 컬럼을 지우지 않고 그대로 두며,
stage_id는 nullable로 추가한 뒤 채운다. 코드가 아직 정수 stage를 읽고 있어도 동작이
바뀌지 않는다. 정수 컬럼 제거는 코드 전환이 끝난 뒤 별도 마이그레이션에서 한다.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "025_character_stage"
down_revision: Union[str, None] = "024_media_stage"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "character_stage",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        # 캐릭터 안에서의 단계 번호. 1~3은 관계 단계, 4 이상은 특전 모드처럼 관계와
        # 무관한 세트가 들어온다. 앱은 이 번호로 세트를 고르고 폴백도 이 순서로 내려간다.
        sa.Column("stage_no", sa.SmallInteger(), nullable=False),
        # 'relationship' | 'bonus'. 관계 진행으로 열리는 단계인지, 다 채운 뒤 열리는
        # 특전 모드인지. 정수 번호만으로는 구분할 수 없던 것이다.
        sa.Column(
            "kind", sa.String(length=20), nullable=False, server_default="relationship"
        ),
        # 사람이 읽는 이름. '알아가는 중' · '여자친구' · '특전' 등.
        sa.Column("label", sa.String(length=100), nullable=True),
        # 이 단계 세트의 의상·장소 메모. 참조 사진이 무엇이었는지 추적하는 데 쓴다.
        sa.Column("look", sa.Text(), nullable=True),
        # 해제 조건 설명. 앱이 잠금 화면에 쓸 수 있다.
        sa.Column("unlock_rule", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["character_id"], ["character.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("character_id", "stage_no", name="uq_character_stage_no"),
    )

    # 기존 데이터로 단계 행을 만든다. 클립과 미디어 양쪽에 흩어진 (캐릭터, 단계) 조합을
    # 모두 모은다 — 한쪽에만 있는 단계도 빠뜨리지 않기 위해서다.
    op.execute(
        """
        INSERT INTO character_stage (character_id, stage_no, kind, label)
        SELECT s.character_id,
               s.stage_no,
               CASE WHEN s.stage_no <= 3 THEN 'relationship' ELSE 'bonus' END,
               CASE s.stage_no
                    WHEN 1 THEN '알아가는 중'
                    WHEN 2 THEN '썸타는 중'
                    WHEN 3 THEN '여자친구'
                    ELSE '특전'
               END
        FROM (
            SELECT character_id, stage AS stage_no FROM character_clip
            UNION
            SELECT character_id, stage AS stage_no FROM character_media
            WHERE stage IS NOT NULL
        ) AS s
        ORDER BY s.character_id, s.stage_no
        """
    )

    # 클립·미디어를 단계 행에 연결한다. 아직 nullable이다 — 코드가 전환되기 전까지
    # 정수 stage가 정본이고, stage_id는 그것을 따라가는 사본이다.
    op.add_column("character_clip", sa.Column("stage_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_character_clip_stage",
        "character_clip",
        "character_stage",
        ["stage_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.execute(
        """
        UPDATE character_clip cc
        SET stage_id = cs.id
        FROM character_stage cs
        WHERE cs.character_id = cc.character_id AND cs.stage_no = cc.stage
        """
    )
    op.create_index(
        "ix_character_clip_stage_status",
        "character_clip",
        ["stage_id", "status"],
        unique=False,
    )

    op.add_column("character_media", sa.Column("stage_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_character_media_stage",
        "character_media",
        "character_stage",
        ["stage_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.execute(
        """
        UPDATE character_media cm
        SET stage_id = cs.id
        FROM character_stage cs
        WHERE cs.character_id = cm.character_id AND cs.stage_no = cm.stage
        """
    )


def downgrade() -> None:
    op.drop_constraint("fk_character_media_stage", "character_media", type_="foreignkey")
    op.drop_column("character_media", "stage_id")
    op.drop_index("ix_character_clip_stage_status", table_name="character_clip")
    op.drop_constraint("fk_character_clip_stage", "character_clip", type_="foreignkey")
    op.drop_column("character_clip", "stage_id")
    op.drop_table("character_stage")
