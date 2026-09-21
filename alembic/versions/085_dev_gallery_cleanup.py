"""dev 갤러리 검수 결과를 반영하고 묶음 게시물을 한 장씩 분리한다.

운영 앱 데이터에는 영향을 주지 않도록 dev CDN 환경에서만 실행한다. 지정된 미디어는
갤러리와 숏츠에서 함께 제거한다. 남은 다중 미디어 게시물은 기존 첫 미디어를 원
게시물에 남기고 나머지를 같은 메타데이터의 새 게시물로 분리한다.

Revision ID: 085_dev_gallery_cleanup
Revises: 084_character_audience_rating
Create Date: 2026-09-21
"""

from __future__ import annotations

import os

from alembic import op


revision = "085_dev_gallery_cleanup"
down_revision = "084_character_audience_rating"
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

    # 선택한 미디어가 숏츠에도 연결돼 있으면 숏츠 행을 함께 제거한다.
    op.execute(f"DELETE FROM shorts WHERE media_id IN ({removed_media_ids})")

    # 사용자가 전체 삭제로 고른 게시물.
    op.execute(
        "DELETE FROM gallery WHERE id IN "
        "(32, 84, 86, 107, 121, 124, 125, 126, 127)"
    )

    # 미디어 허브에서 사용자가 고른 묶음 게시물의 특정 장만 제거한다.
    op.execute(
        "DELETE FROM gallery_media WHERE (gallery_id, media_id) IN ("
        "(77, 1170), (77, 1171), (76, 1168), "
        "(75, 1163), (75, 1164), (82, 1577)"
        ")"
    )

    # 이제 다른 기능에서 참조하지 않는 선택 미디어의 DB 원본과 변형 레코드를 정리한다.
    # FileStore와 MediaTag는 media FK의 ON DELETE CASCADE로 함께 사라진다. S3 객체는
    # 즉시 삭제하지 않아 운영자가 필요할 때 백업 경로로 복구할 수 있다.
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

    # 남은 다중 미디어 게시물을 모두 한 미디어당 한 게시물로 분리한다.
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
