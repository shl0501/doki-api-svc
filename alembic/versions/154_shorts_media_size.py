"""Fill the missing width/height of seven shorts originals.

쇼츠 목록을 원본 비율대로 엇갈려 놓으려면 그림을 받기 전에 크기를 알아야 한다
(`shorts_dimensions`). 지금 노출 중인 쇼츠 26편 중 7편의 원본 `file_store` 행에 크기가
비어 있어, 앱이 영상을 받은 뒤에야 칸 높이를 정하고 목록이 한 번 튄다. 이 7편은 예전 시드
번들로 들어온 행이라 크기가 안 실렸다 — 지금의 적재 스크립트(`load_content_media`)는 크기를
필수로 받는다.

값은 2026-10-29 CDN 의 원본 파일에서 읽었다(mp4 는 tkhd, png 는 픽셀 크기).
media_id 만 믿지 않고 원본 키의 자산 폴더 조각까지 맞을 때, 그리고 크기가 비어 있을 때만
채운다. 다른 환경에서 같은 번호가 다른 자산이면 아무것도 하지 않는다.

Revision ID: 154_shorts_media_size
Revises: 153_notification_permission
Create Date: 2026-10-29
"""

import sqlalchemy as sa
from alembic import op


revision = "154_shorts_media_size"
down_revision = "153_notification_permission"
branch_labels = None
depends_on = None


#: (media_id, 원본 키의 자산 폴더 조각, 가로, 세로)
SIZES = [
    (1726, "abb6075a3c774f46837a3a955b7c4782", 720, 1264),
    (1727, "29c41bea1c6748afa7ea08fbfc341c48", 314, 557),
    (1728, "6a0bb0d2283742808e56cdf608934ad2", 313, 557),
    (1729, "ff215e82d2984b8cbb9fb283acc57fca", 720, 1264),
    (1730, "94e32ee43e414eb181953f10afb562f3", 720, 1264),
    (1748, "30124d8702324958896c6ccfbd2fa9f7", 528, 560),
    (1749, "99a604910e8346ec843d5664d4a208fc", 528, 560),
]


def upgrade() -> None:
    bind = op.get_bind()
    for media_id, folder, width, height in SIZES:
        bind.execute(
            sa.text(
                "UPDATE file_store SET width = :w, height = :h "
                "WHERE media_id = :m AND variant_type = 'original' "
                "AND key LIKE :k AND width IS NULL AND height IS NULL"
            ),
            {"w": width, "h": height, "m": media_id, "k": f"%/{folder}/%"},
        )


def downgrade() -> None:
    # 이 리비전이 넣은 값과 같을 때만 비운다. 그 뒤 손으로 고친 값은 건드리지 않는다.
    bind = op.get_bind()
    for media_id, folder, width, height in SIZES:
        bind.execute(
            sa.text(
                "UPDATE file_store SET width = NULL, height = NULL "
                "WHERE media_id = :m AND variant_type = 'original' "
                "AND key LIKE :k AND width = :w AND height = :h"
            ),
            {"w": width, "h": height, "m": media_id, "k": f"%/{folder}/%"},
        )
