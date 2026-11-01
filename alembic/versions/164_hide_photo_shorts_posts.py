"""사진을 쇼츠·게시물에서 내린다 — 쇼츠·게시물은 영상만 둔다(2026-11-02 사용자 지시).

지우지 않고 is_active 만 끈다. 좋아요 기록과 파일이 남고, downgrade 로 되돌린다.

Revision ID: 164_hide_photo_shorts_posts
Revises: 163_shorts_view
Create Date: 2026-11-02
"""

from alembic import op


revision = "164_hide_photo_shorts_posts"
down_revision = "163_shorts_view"
branch_labels = None
depends_on = None

# (캐릭터 id, 미디어 id). 캐릭터까지 맞아야 바뀐다.
# 1183·1184·1056 은 쇼츠가 없는 게시물이고, 1728 은 대시보드에서 먼저 내렸다.
PHOTOS = (
    (8, 1727), (8, 1728),  # 서지안
    (6, 1731), (6, 1732), (6, 1733), (6, 1734), (6, 1735), (6, 1736),  # 한소민
    (6, 1183), (6, 1184),  # 한소민
    (7, 1056),  # 정다은
)
_VALUES = ", ".join(f"({character_id}, {media_id})" for character_id, media_id in PHOTOS)


def _set_active(value: str) -> None:
    op.execute(
        f"UPDATE shorts SET is_active = {value} "
        f"WHERE (character_id, media_id) IN ({_VALUES})"
    )
    op.execute(
        f"UPDATE gallery SET is_active = {value} WHERE id IN ("
        "SELECT g.id FROM gallery g "
        "JOIN gallery_media gm ON gm.gallery_id = g.id "
        f"WHERE (g.character_id, gm.media_id) IN ({_VALUES}))"
    )


def upgrade() -> None:
    _set_active("false")


def downgrade() -> None:
    _set_active("true")
