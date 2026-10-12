"""dev 콘텐츠 검수(2026-10-04) — 게시물 22개와 숏츠 3개를 내린다.

운영자가 검토 화면에서 번호로 고른 것이다.
게시물: 이하은 P22·P104, 서지안 P36·P54·P57·P134·P139·P140·P141·P142·P144·P145·P146, 정다은 P39·P59·P62·P137·P147·P149, 박세라 P76·P151, 한소민 P80
숏츠: S83, S85, S86
게시물 번호는 묶음 게시물을 분리하며 매겨진 것이라 환경마다 같다는 보장이 없어서,
**미디어 id** 로 지운다. 같은 미디어가 숏츠에도 걸려 있으면(S85) 함께 내린다.

085·086 과 같은 방식이다. dev CDN 환경에서만 돈다. 당시에는 시드 작업이 되살리지 않도록
`scripts/seed.py` 가 같은 목록을 따로 갖고 있었다. 2026-10-12 에 시드 번들을 dev 에서 다시
뽑으면서 이 행들이 번들에서 빠졌고 그 목록도 없앴다.

S3 객체는 지우지 않는다. 되돌리려면 지운 행을 옛 번들(2026-09-23)에서 가져와 다시 넣어야
한다(좋아요 기록은 돌아오지 않는다).

Revision ID: 104_dev_content_review_20261004
Revises: 103_paid_credit_expiry
"""

from __future__ import annotations

import os

from alembic import op


revision = "104_dev_content_review_20261004"
down_revision = "103_paid_credit_expiry"
branch_labels = None
depends_on = None

REMOVED_MEDIA_IDS = "993, 1046, 1047, 1055, 1057, 1101, 1102, 1103, 1104, 1105, 1115, 1116, 1117, 1118, 1124, 1125, 1131, 1132, 1166, 1167, 1182, 1721"


def _is_dev() -> bool:
    return "cdn.dev.dokilabs.com" in os.getenv("CDN_BASE_URL", "")


def upgrade() -> None:
    if not _is_dev():
        return

    # 같은 미디어를 쓰는 숏츠. 좋아요·상품 연결은 FK CASCADE 로 함께 사라진다.
    op.execute(f"DELETE FROM shorts WHERE media_id IN ({REMOVED_MEDIA_IDS})")

    # 이 미디어만 담고 있던 게시물. 연결(gallery_media)과 좋아요는 CASCADE 로 사라진다.
    # 다른 미디어가 함께 남아 있는 게시물은 건드리지 않고 연결만 끊는다.
    op.execute(
        f"""
        DELETE FROM gallery AS g
        WHERE EXISTS (
            SELECT 1 FROM gallery_media gm
            WHERE gm.gallery_id = g.id AND gm.media_id IN ({REMOVED_MEDIA_IDS})
        )
        AND NOT EXISTS (
            SELECT 1 FROM gallery_media gm
            WHERE gm.gallery_id = g.id AND gm.media_id NOT IN ({REMOVED_MEDIA_IDS})
        )
        """
    )
    op.execute(f"DELETE FROM gallery_media WHERE media_id IN ({REMOVED_MEDIA_IDS})")

    # 다른 기능이 참조하지 않는 미디어 원본과 변형 레코드. FileStore·MediaTag 는 media FK 의
    # ON DELETE CASCADE 로 함께 사라진다.
    op.execute(
        f"""
        DELETE FROM media AS m
        WHERE m.id IN ({REMOVED_MEDIA_IDS})
          AND NOT EXISTS (SELECT 1 FROM gallery_media x WHERE x.media_id = m.id)
          AND NOT EXISTS (SELECT 1 FROM shorts x WHERE x.media_id = m.id)
          AND NOT EXISTS (SELECT 1 FROM character_media x WHERE x.media_id = m.id)
          AND NOT EXISTS (SELECT 1 FROM chatting_media x WHERE x.media_id = m.id)
          AND NOT EXISTS (SELECT 1 FROM character_video x WHERE x.media_id = m.id)
          AND NOT EXISTS (SELECT 1 FROM character_action x WHERE x.media_id = m.id)
          AND NOT EXISTS (SELECT 1 FROM character_clip x WHERE x.media_id = m.id)
          AND NOT EXISTS (SELECT 1 FROM character_photo x WHERE x.media_id = m.id)
        """
    )


def downgrade() -> None:
    # 운영 검수에 따른 비가역 데이터 정리다. 시드 재적재로만 복구한다.
    pass
