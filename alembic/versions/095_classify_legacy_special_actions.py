"""이서연 레거시 특별행동의 섹터를 DB에 확정한다.

094 배포 후 공개 API를 전 캐릭터 대상으로 점검하면서 이서연의 구형
character_action 12개가 클라이언트 폴백으로는 애교에 보이지만 DB에는
action_category=NULL로 남은 것을 확인했다. 검수 결과와 기존 화면 동작을
일치시키기 위해 이 12개를 aegyo로 백필한다.

Revision ID: 095_legacy_action_categories
Revises: 094_clip_content_flags
Create Date: 2026-09-25
"""

from alembic import op
import sqlalchemy as sa


revision = "095_legacy_action_categories"
down_revision = "094_clip_content_flags"
branch_labels = None
depends_on = None


_LEGACY_AEGYO_PREDICATE = """
character_id = 2
AND label IN (
    '하트 뿅', '손 흔들기', '윙크', '뽀뽀', '셀카 찍기', '엄지척',
    '브이', '삐짐', '놀람', '박수', '고개 끄덕', '애교'
)
"""


def upgrade() -> None:
    op.execute(
        sa.text(
            f"""
            UPDATE character_action
               SET action_category = 'aegyo'
             WHERE action_category IS NULL
               AND {_LEGACY_AEGYO_PREDICATE}
            """
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            f"""
            UPDATE character_action
               SET action_category = NULL
             WHERE action_category = 'aegyo'
               AND {_LEGACY_AEGYO_PREDICATE}
            """
        )
    )
