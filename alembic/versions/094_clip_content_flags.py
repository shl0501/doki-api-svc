"""특별행동 영상에 유료·성인 콘텐츠 표시값을 둔다.

기존 클립은 지금까지 별도 표시 없이 노출됐으므로 NULL/free/ALL로 보존한 뒤 검수 결과를
clip_key별로 반영한다. 박세라의 `다리 벌려 앉기`·`끈 내리기`만 운영자 지정에 따라
private/paid/ADULT로 초기화한다. 이 컬럼은
우선 운영 분류와 API 표시를 위한 메타데이터이며, 가격·구매 권한·성인 접근 차단은 후속 범위다.

Revision ID: 094_clip_content_flags
Revises: 093_character_voice_language
Create Date: 2026-09-23
"""

from alembic import op
import sqlalchemy as sa


revision = "094_clip_content_flags"
down_revision = "093_character_voice_language"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "character_clip",
        sa.Column(
            "access_tier",
            sa.String(length=20),
            server_default=sa.text("'free'"),
            nullable=False,
        ),
    )
    op.add_column(
        "character_clip",
        sa.Column(
            "audience_rating",
            sa.String(length=10),
            server_default=sa.text("'ALL'"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_character_clip_access_tier",
        "character_clip",
        "access_tier IN ('free','paid')",
    )
    op.create_check_constraint(
        "ck_character_clip_audience_rating",
        "character_clip",
        "audience_rating IN ('ALL','ADULT')",
    )
    op.add_column(
        "character_clip",
        sa.Column(
            "action_category",
            sa.String(length=20),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        "ck_character_clip_action_category",
        "character_clip",
        "action_category IN ('aegyo','touch','sexy','private')",
    )
    # 검수 페이지의 최종 분류. 같은 clip_key는 캐릭터·stage가 달라도 같은 동작이다.
    op.execute(
        sa.text(
            """
            UPDATE character_clip
               SET action_category = 'aegyo'
             WHERE clip_key IN (
                 'aegyo', 'aegyo_bbuing', 'cat_paws', 'cheek_cup',
                 'cheek_poke', 'cheek_squish', 'double_cheek_poke',
                 'flower_pose', 'gwiyomi', 'mini_heart_wink',
                 'nose_wiggle', 'sway_aegyo'
             )
            """
        )
    )
    op.execute(
        sa.text(
            """
            UPDATE character_clip
               SET action_category = 'sexy'
             WHERE clip_key IN (
                 'groove_sway', 'hair_flip', 'hip_pop_pose', 'hip_sway',
                 'lip_touch_gaze', 'over_shoulder_look', 'shoulder_tease',
                 'tie_hair'
             )
            """
        )
    )
    op.add_column(
        "character_action",
        sa.Column(
            "access_tier",
            sa.String(length=20),
            server_default=sa.text("'free'"),
            nullable=False,
        ),
    )
    op.add_column(
        "character_action",
        sa.Column(
            "audience_rating",
            sa.String(length=10),
            server_default=sa.text("'ALL'"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_character_action_access_tier",
        "character_action",
        "access_tier IN ('free','paid')",
    )
    op.create_check_constraint(
        "ck_character_action_audience_rating",
        "character_action",
        "audience_rating IN ('ALL','ADULT')",
    )
    op.add_column(
        "character_action",
        sa.Column(
            "action_category",
            sa.String(length=20),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        "ck_character_action_action_category",
        "character_action",
        "action_category IN ('aegyo','touch','sexy','private')",
    )
    op.execute(
        sa.text(
            """
            UPDATE character_action
               SET action_category = CASE
                   WHEN label = '치마 올리기' THEN 'sexy'
                   WHEN label IN ('다리 벌려 앉기', '끈 내리기') THEN 'private'
                   ELSE action_category
               END
             WHERE character_id = 4
               AND label IN ('치마 올리기', '다리 벌려 앉기', '끈 내리기')
            """
        )
    )
    # 운영자가 명시적으로 유료·성인으로 지정한 박세라 레거시 특별행동.
    op.execute(
        sa.text(
            """
            UPDATE character_action
               SET access_tier = 'paid',
                   audience_rating = 'ADULT'
             WHERE character_id = 4
               AND label IN ('다리 벌려 앉기', '끈 내리기')
            """
        )
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_character_action_action_category", "character_action", type_="check"
    )
    op.drop_column("character_action", "action_category")
    op.drop_constraint(
        "ck_character_action_audience_rating", "character_action", type_="check"
    )
    op.drop_constraint(
        "ck_character_action_access_tier", "character_action", type_="check"
    )
    op.drop_column("character_action", "audience_rating")
    op.drop_column("character_action", "access_tier")
    op.drop_constraint(
        "ck_character_clip_action_category", "character_clip", type_="check"
    )
    op.drop_column("character_clip", "action_category")
    op.drop_constraint(
        "ck_character_clip_audience_rating", "character_clip", type_="check"
    )
    op.drop_constraint(
        "ck_character_clip_access_tier", "character_clip", type_="check"
    )
    op.drop_column("character_clip", "audience_rating")
    op.drop_column("character_clip", "access_tier")
