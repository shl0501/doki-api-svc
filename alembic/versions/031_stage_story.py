"""단계마다 그 챕터의 이야기를 담는다.

통화에 들어가기 전에 '지금 우리가 어떤 사이고, 이 통화가 어디서 이어지는가'를
읽히려면 그 이야기가 어딘가 있어야 한다. 지금까지는 앱 안에 세 개짜리 문구가
고정돼 있어서 캐릭터가 누구든 같은 이야기를 읽었다 — 서지안도 유이도 '친구
소개로 오늘 처음 만난 사이'였다.

`look` 이 아니라 새 칸을 쓴다. `look` 은 의상·장소 메모(운영용)이고 이건
사용자가 읽을 글이다. 둘을 한 칸에 담으면 어느 쪽 규칙으로 쓰인 값인지
알 수 없게 된다.

비어 있어도 된다. 앱은 값이 없으면 예전처럼 앱 안 문구로 떨어진다.

Revision ID: 031_stage_story
Revises: 030_event_log
"""

from alembic import op
import sqlalchemy as sa

revision = "031_stage_story"
down_revision = "030_event_log"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("character_stage", sa.Column("story", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("character_stage", "story")
