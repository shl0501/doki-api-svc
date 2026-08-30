"""Add voice.voice_set — the character→voice-actor mapping's authority column.

voice-service 는 발화 접수에 보이스 세트("1-ai") 직접 지정만 받고, 매핑의 정본은
플랫폼(우리) 몫이다. 이 컬럼이 그 정본이다: 통화 세션을 열 때 chat-svc 에
voiceSet 으로 실려 가 run 에 pin 된다. NULL = 그 캐릭터는 음성 없이(자막만) 돈다.
"""

import sqlalchemy as sa
from alembic import op

revision = "039_voice_set"
down_revision = "038_character_catalog"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("voice", sa.Column("voice_set", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("voice", "voice_set")
