"""만남 전 이야기의 사진을 미디어에 연결하는 컬럼(ADR-0032).

왜: 이야기 사진은 `image_url` 절대 URL 로 저장돼 그대로 응답에 나갔다. 그 주소는 terraform 밖의
옛 CDN 을 가리켜서, 이 서비스의 버킷·CDN·키 규약을 하나도 거치지 않았다. 사진도 다른 미디어와
같은 길(`media` → `file_store.key` → `storage.media_url`)로 내보내기 위해 두 표에
`image_media_id` 를 더한다.

`image_url` 은 지우지 않는다. 내려주는 주소가 아니라 묶음 파일·시드·옛 마이그레이션이 "어느
그림인가"를 적는 원천 이름으로 남는다. 연결은 배포 잡(`scripts.load_stage_intro_panels` 의 마지막
단계)이 한다 — 그림을 올려야 해서 마이그레이션이 할 수 없다.

되돌리기: 컬럼을 내린다. 만든 미디어와 객체는 남는다.

Revision ID: 132_story_image_media
Revises: 131_media_access_class_keys
Create Date: 2026-10-08
"""

import sqlalchemy as sa
from alembic import op

revision = "132_story_image_media"
down_revision = "131_media_access_class_keys"
branch_labels = None
depends_on = None

_TABLES = ("character_stage_intro_panel", "character_stage_intro_page")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(table, sa.Column("image_media_id", sa.BigInteger(), nullable=True))
        op.create_foreign_key(
            f"fk_{table}_image_media", table, "media", ["image_media_id"], ["id"], ondelete="SET NULL"
        )


def downgrade() -> None:
    for table in _TABLES:
        op.drop_constraint(f"fk_{table}_image_media", table, type_="foreignkey")
        op.drop_column(table, "image_media_id")
