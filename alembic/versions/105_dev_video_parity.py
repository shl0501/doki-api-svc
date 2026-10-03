"""dev 영상 콘텐츠를 숏츠와 게시물 양쪽에 맞춘다.

2026-10-04 운영자가 정한 규칙: **숏츠에 뜨는 것과 갤러리(게시물)에 뜨는 것은 같은 것이다.**
이 리비전은 그 규칙을 이미 올라가 있는 **영상**에 적용한다.

- 숏츠에만 있는 영상 → 같은 미디어로 게시물을 만든다(설명·등급·작성 시각을 그대로 옮긴다).
- 게시물에만 있는 영상 → 같은 미디어로 숏츠를 만든다. 순서는 맨 뒤(`sort_order = -1`)다 —
  오래된 영상이 새 id 를 받았다고 피드 맨 앞에 튀어나오면 안 된다.
- 양쪽에 다 있는 영상의 설명은 숏츠 문구로 통일한다. 숏츠에 문구가 없으면 게시물 것을 쓴다.
- 등급은 어느 한쪽이 ADULT 면 양쪽 다 ADULT 로 둔다(막는 쪽으로 맞춘다).

사진은 건드리지 않는다. 사진은 영상으로 교체할 예정이라 그때 양쪽에 함께 올린다.

085·086·104 와 같이 dev CDN 환경에서만 돈다. 시드 작업은 없는 행만 넣으므로(있는 행은
건너뛴다) 여기서 만든 행과 고친 설명을 되돌리지 않는다.

Revision ID: 105_dev_video_parity
Revises: 104_dev_content_review_20261004
"""

from __future__ import annotations

import os

from alembic import op


revision = "105_dev_video_parity"
down_revision = "104_dev_content_review_20261004"
branch_labels = None
depends_on = None


def _is_dev() -> bool:
    return "cdn.dev.dokilabs.com" in os.getenv("CDN_BASE_URL", "")


def upgrade() -> None:
    if not _is_dev():
        return

    # 1) 숏츠에만 있는 영상 → 게시물. 게시물 id 는 시퀀스가 준다.
    op.execute(
        """
        DO $$
        DECLARE
            source RECORD;
            new_gallery_id BIGINT;
        BEGIN
            FOR source IN
                SELECT s.character_id, s.media_id, s.caption, s.audience_rating, s.created_at
                FROM shorts AS s
                JOIN media AS m ON m.id = s.media_id
                WHERE m.media_type = 'video'
                  AND NOT EXISTS (SELECT 1 FROM gallery_media gm WHERE gm.media_id = s.media_id)
                ORDER BY s.id
            LOOP
                INSERT INTO gallery (character_id, audience_rating, caption, created_at)
                VALUES (source.character_id, source.audience_rating, source.caption, source.created_at)
                RETURNING id INTO new_gallery_id;

                INSERT INTO gallery_media (gallery_id, media_id, content_order)
                VALUES (new_gallery_id, source.media_id, 0);
            END LOOP;
        END $$;
        """
    )

    # 2) 게시물에만 있는 영상 → 숏츠. 한 게시물에 미디어가 하나인 것만(dev 는 085 가 전부 분리했다).
    op.execute(
        """
        INSERT INTO shorts (character_id, media_id, caption, audience_rating, sort_order, created_at)
        SELECT g.character_id, gm.media_id, g.caption, g.audience_rating, -1, g.created_at
        FROM gallery AS g
        JOIN gallery_media AS gm ON gm.gallery_id = g.id
        JOIN media AS m ON m.id = gm.media_id
        WHERE m.media_type = 'video'
          AND (SELECT COUNT(*) FROM gallery_media x WHERE x.gallery_id = g.id) = 1
          AND NOT EXISTS (SELECT 1 FROM shorts s WHERE s.media_id = gm.media_id)
        ORDER BY g.id
        """
    )

    # 3) 설명 통일 — 숏츠 문구가 있으면 그것, 없으면 게시물 것.
    op.execute(
        """
        UPDATE gallery AS g
        SET caption = s.caption
        FROM gallery_media AS gm
        JOIN shorts AS s ON s.media_id = gm.media_id
        JOIN media AS m ON m.id = gm.media_id
        WHERE gm.gallery_id = g.id
          AND m.media_type = 'video'
          AND (SELECT COUNT(*) FROM gallery_media x WHERE x.gallery_id = g.id) = 1
          AND NULLIF(BTRIM(s.caption), '') IS NOT NULL
          AND g.caption IS DISTINCT FROM s.caption
        """
    )
    op.execute(
        """
        UPDATE shorts AS s
        SET caption = g.caption
        FROM gallery_media AS gm
        JOIN gallery AS g ON g.id = gm.gallery_id
        JOIN media AS m ON m.id = gm.media_id
        WHERE gm.media_id = s.media_id
          AND m.media_type = 'video'
          AND (SELECT COUNT(*) FROM gallery_media x WHERE x.gallery_id = g.id) = 1
          AND NULLIF(BTRIM(s.caption), '') IS NULL
          AND NULLIF(BTRIM(g.caption), '') IS NOT NULL
        """
    )

    # 4) 등급 — 한쪽이라도 ADULT 면 양쪽 다 ADULT.
    op.execute(
        """
        UPDATE gallery AS g
        SET audience_rating = 'ADULT'
        FROM gallery_media AS gm
        JOIN shorts AS s ON s.media_id = gm.media_id
        JOIN media AS m ON m.id = gm.media_id
        WHERE gm.gallery_id = g.id
          AND m.media_type = 'video'
          AND s.audience_rating = 'ADULT'
          AND g.audience_rating <> 'ADULT'
        """
    )
    op.execute(
        """
        UPDATE shorts AS s
        SET audience_rating = 'ADULT'
        FROM gallery_media AS gm
        JOIN gallery AS g ON g.id = gm.gallery_id
        JOIN media AS m ON m.id = gm.media_id
        WHERE gm.media_id = s.media_id
          AND m.media_type = 'video'
          AND g.audience_rating = 'ADULT'
          AND s.audience_rating <> 'ADULT'
        """
    )


def downgrade() -> None:
    # 새로 만든 행과 고친 설명을 가려낼 표식이 없다. 되돌릴 일이 생기면 해당 게시물·숏츠를
    # 새 리비전으로 지운다(104 와 같은 방식).
    pass
