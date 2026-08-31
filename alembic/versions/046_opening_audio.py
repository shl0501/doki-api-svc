"""첫 대사 음성을 미리 만들어 두고 그 주소를 담는다.

첫 소리까지 9~11초가 걸리는데 그 대부분이 첫 대사 합성이다. 그런데 첫 대사는
단계마다 고정된 문구다 — 매번 새로 만들 이유가 없다.

미리 합성해 S3 에 올리고 여기에 주소를 둔다. 앱은 소개 화면을 넘기는 동안 받아
두었다가 통화가 열리는 순간 바로 튼다.

`opening_line` 을 고치면 이 값은 낡는다. 그때는 합성 스크립트를 다시 돌린다 —
낡은 채로 두면 화면과 소리가 다른 말을 한다.
"""

import sqlalchemy as sa
from alembic import op

revision = "046_opening_audio"
# 043_notice_config 는 아직 main 에 올라오지 않은 다른 사람의 마이그레이션이다.
# main 의 끝(045)에 잇는다 — 043 이 올라올 때 그쪽이 이 뒤로 이어 붙는다(044 주석 참조).
down_revision = "045_stage_intro"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("character_stage", sa.Column("opening_audio_url", sa.Text(), nullable=True))
    #: 어떤 문구로 만든 소리인지. 문구가 바뀌었는데 소리가 그대로면 여기로 알아챈다.
    op.add_column("character_stage", sa.Column("opening_audio_line", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("character_stage", "opening_audio_line")
    op.drop_column("character_stage", "opening_audio_url")
