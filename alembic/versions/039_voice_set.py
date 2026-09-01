"""Add voice.voice_set — the character→voice-actor mapping's authority column.

voice-service는 발화 접수에 영구 UUID voice_id 직접 지정만 받고, 매핑의 정본은
플랫폼(우리) 몫이다. 레거시 컬럼명은 voice_set이지만 값은 Voice UUID다. 통화
세션을 열 때 chat-svc에 voiceSet으로 실려 가 run에 pin된다. NULL이면 그 캐릭터는
음성 없이(자막만) 돈다.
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
