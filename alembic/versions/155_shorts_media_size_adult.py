"""Fill the missing width/height of the remaining thirteen shorts originals.

154 가 채운 7편은 운영(prod) 목록만 보고 고른 것이었다. 실제 유저가 쓰는 dev 목록에는 쇼츠가
58편이고, 크기가 빈 원본이 13편 더 있다 — 전부 19금(본인인증 잠금)이라 공개 API 로는 원본을
받을 수 없던 편이다. 값은 2026-10-29 콘텐츠 관리 대시보드가 주는 원본 주소에서 읽었고
(영상은 videoWidth/Height, 사진은 naturalWidth/Height), 흐린 사본의 비율과도 맞는다.

154 와 같은 규칙이다: 원본 키의 자산 폴더 조각까지 맞고 크기가 비어 있을 때만 채우고,
downgrade 는 이 값과 같을 때만 비운다.

Revision ID: 155_shorts_media_size_adult
Revises: 154_shorts_media_size
Create Date: 2026-10-29
"""

import sqlalchemy as sa
from alembic import op


revision = "155_shorts_media_size_adult"
down_revision = "154_shorts_media_size"
branch_labels = None
depends_on = None


#: (media_id, 원본 키의 자산 폴더 조각, 가로, 세로)
SIZES = [
    (1578, "3a9af1ed85a14df185af458e7b3d12db", 816, 1104),
    (1731, "89f4c2f4bc6d45d5ae9100db0650fa8d", 362, 482),
    (1732, "7be4ca55ce2e43de89631d7d83bc4f86", 362, 482),
    (1733, "aa5682d02e1349b585f1f26fc415d2a1", 362, 483),
    (1734, "57ec28f3f88a42bfa3f92d33fe4d46ed", 1122, 1402),
    (1735, "92f458bb1374467e8865b29cd87517f5", 1122, 1402),
    (1736, "dee0ff849d544a00a1da140aaf8d1f84", 1122, 1402),
    (1738, "59f94e1ca7804eb7a2bfd23a8f81ab5f", 816, 1104),
    (1739, "b84e81cd6b264458a1958c9c1522e1cd", 848, 1072),
    (1744, "8848ceeb254d456f97ce013d0a9e8cb9", 720, 1264),
    (1745, "586cbf2bdaf14ba3b9f105126a3edde5", 400, 736),
    (1746, "b432932e34b54b03ad74b7300e9a52d1", 720, 1264),
    (1747, "3d102597d1774b50a63dfcd676ef8844", 720, 1264),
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
