"""voice.voice_set 를 실제로 만든다 — 039 가 DB 에 적용되지 않은 채 지나갔다.

`041_moderation` 의 down_revision 을 `040_terms_document` 에서 `039_voice_set` 으로
갈아끼울 때, DB 는 이미 그 뒤 번호로 찍혀 있어서 039 가 실행되지 않았다. 그래서
alembic 은 적용됐다고 믿지만 컬럼은 없다.

이게 통화 음성이 통째로 죽은 원인이다. chat-svc 는 2026-08-30 에 들어온 변경부터
run 에 pin 된 voice_set 이 없으면 tts 요청을 **아예 보내지 않는다**(자막 폴백).
우리 쪽 `_voice_set_for` 는 없는 컬럼을 읽다 예외를 삼키고 None 을 돌려주고 있었다.

백필은 지금 살아 있는 성우가 `1-ai`, `3-ai` 둘뿐이라 전부 `1-ai` 로 채운다.
캐릭터마다 어느 성우를 쓸지는 제품 결정이므로, 정해지면 이 컬럼만 갱신하면 된다.
"""

import sqlalchemy as sa
from alembic import op

revision = "044_voice_set_repair"
# origin/main 의 끝은 042 다. 043_notice_config 는 아직 올라오지 않은 다른 사람의
# 작업이라 여기 물리면 원격에서 체인이 끊긴다. 그쪽이 올라올 때 043 의
# down_revision 을 044 로 옮기면 한 줄로 이어진다.
down_revision = "042_member_profile"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    exists = connection.scalar(
        sa.text(
            "SELECT 1 FROM information_schema.columns"
            " WHERE table_name = 'voice' AND column_name = 'voice_set'"
        )
    )
    if not exists:
        op.add_column("voice", sa.Column("voice_set", sa.Text(), nullable=True))
    # 이미 값이 있는 행은 건드리지 않는다 — 손으로 정한 매핑을 덮으면 안 된다.
    connection.execute(sa.text("UPDATE voice SET voice_set = '1-ai' WHERE voice_set IS NULL"))


def downgrade() -> None:
    # 컬럼은 039 의 것이다. 여기서는 백필만 되돌린다.
    op.get_bind().execute(sa.text("UPDATE voice SET voice_set = NULL WHERE voice_set = '1-ai'"))
