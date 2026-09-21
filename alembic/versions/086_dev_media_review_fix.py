"""dev seed가 되살린 검수 제외 미디어를 다시 정리한다.

085가 DB를 정리한 직후 기존 seed bundle이 삭제 행을 다시 삽입했다. seed loader의
dev 전용 필터와 함께 배포해 현재 dev DB를 수렴시키며 운영 환경에서는 실행하지 않는다.

Revision ID: 086_dev_media_review_fix
Revises: 085_dev_gallery_cleanup
Create Date: 2026-09-21
"""

from __future__ import annotations

import os

from alembic import op


revision = "086_dev_media_review_fix"
down_revision = "085_dev_gallery_cleanup"
branch_labels = None
depends_on = None


def _is_dev() -> bool:
    return "cdn.dev.dokilabs.com" in os.getenv("CDN_BASE_URL", "")


def upgrade() -> None:
    if not _is_dev():
        return

    removed_media_ids = (
        "1025, 1026, 1027, 1163, 1164, 1168, 1170, 1171, 1577, "
        "1699, 1701, 1724, 1737, 1740, 1741, 1742, 1743"
    )

    op.execute(f"DELETE FROM shorts WHERE media_id IN ({removed_media_ids})")
    op.execute(
        "DELETE FROM gallery WHERE id IN "
        "(32, 84, 86, 107, 121, 124, 125, 126, 127)"
    )
    op.execute(
        "DELETE FROM gallery_media WHERE (gallery_id, media_id) IN ("
        "(77, 1170), (77, 1171), (76, 1168), "
        "(75, 1163), (75, 1164), (82, 1577)"
        ")"
    )
    op.execute(
        f"""
        DELETE FROM media AS m
        WHERE m.id IN ({removed_media_ids})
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

    # 085 이후와 새 dev DB 모두 같은 1게시물-1미디어 상태로 수렴시킨다.
    op.execute(
        """
        DO $$
        DECLARE
            source_gallery RECORD;
            media_link RECORD;
            new_gallery_id BIGINT;
        BEGIN
            FOR source_gallery IN
                SELECT g.id, g.character_id, g.access_tier, g.unlock_cost,
                       g.caption, g.created_at
                FROM gallery AS g
                WHERE (SELECT COUNT(*) FROM gallery_media gm WHERE gm.gallery_id = g.id) > 1
                ORDER BY g.id
            LOOP
                FOR media_link IN
                    SELECT gm.id
                    FROM gallery_media AS gm
                    WHERE gm.gallery_id = source_gallery.id
                    ORDER BY gm.content_order NULLS FIRST, gm.id
                    OFFSET 1
                LOOP
                    INSERT INTO gallery (
                        character_id, access_tier, unlock_cost, caption, created_at
                    ) VALUES (
                        source_gallery.character_id,
                        source_gallery.access_tier,
                        source_gallery.unlock_cost,
                        source_gallery.caption,
                        source_gallery.created_at
                    ) RETURNING id INTO new_gallery_id;

                    UPDATE gallery_media
                    SET gallery_id = new_gallery_id, content_order = 0
                    WHERE id = media_link.id;
                END LOOP;

                UPDATE gallery_media
                SET content_order = 0
                WHERE gallery_id = source_gallery.id;
            END LOOP;
        END $$;
        """
    )


def downgrade() -> None:
    # 운영 검수에 따른 비가역 데이터 정리다. 배포 전 DB 백업으로만 복구한다.
    pass

