"""윤채린의 이름을 남규리로 바꾼다.

사용자가 2026-10-05 이름을 바꿨다. 이름(`character.name`)만 바꾼다. handle(`yoon-chaerin`)과
character_uid·stage_uid 는 그대로 둔다 — 만남 전 이야기·프로필 카드 묶음과 chat-svc 콘텐츠가
handle·UID 로 이 캐릭터를 찾기 때문이다. 그 캐릭터가 없는 환경에서는 아무것도 하지 않는다.

대표 사진·영상 잡(set_profile_photos, load_character_media)은 이름으로 캐릭터를 찾으므로 같은
배포에서 새 이름을 쓴다. 배포는 마이그레이션이 잡보다 먼저 돈다.

Revision ID: 112_rename_chaerin_to_gyuri
Revises: 111_dev_show_yoon_chaerin
"""

from alembic import op

revision = "112_rename_chaerin_to_gyuri"
down_revision = "111_dev_show_yoon_chaerin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("UPDATE character SET name = '남규리' WHERE handle = 'yoon-chaerin' AND name = '윤채린'")


def downgrade() -> None:
    op.execute("UPDATE character SET name = '윤채린' WHERE handle = 'yoon-chaerin' AND name = '남규리'")
