"""미디어 키를 접근 등급 구조로 옮기기 위한 스키마(ADR-0032).

왜: 원본은 서명 주소로만 열고, 객체 키를 `api-svc/{public|protected}/characters/{id}/{assetId}/…`
로 옮긴다. 폴더 이름(assetId)이 무작위가 되므로 두 가지가 필요하다.

1. `file_store.source_ref` — 적재 도구가 "이 원천을 이미 올렸나"를 판별하는 값. 지금까지는
   키가 그 역할을 했다(키가 내용 해시·클립 이름이었다). 키가 무작위가 되면 같은 원천을 다시
   올릴 때마다 새 키가 나오므로 판별을 키에 맡길 수 없다. 기존 행은 지금 키로 채운다 — 옛
   구조의 키가 곧 그 파일의 원천 이름이었다.

2. `media_relocation` — 옛 키 ↔ 새 키 대응과 진행 상태. 이전 잡(`scripts.relocate_media`)이
   쓴다. 객체 복사와 DB 교체 사이에 죽어도 같은 새 키로 이어 가게 하고, 옛 객체를 지우지 않는
   동안 되돌릴 근거로 남는다. 모델은 없다 — 이전이 끝나면 표를 내린다.

되돌리기: 컬럼과 표를 내린다. 이미 새 구조로 옮긴 키는 되돌리지 않는다(옛 객체가 남아 있으면
`media_relocation` 을 읽어 손으로 되돌릴 수 있지만, 이 downgrade 는 그 표를 지운다 — 되돌릴
거면 먼저 표를 덤프한다).

Revision ID: 131_media_access_class_keys
Revises: 130_chat_room_preferences
Create Date: 2026-10-08
"""

import sqlalchemy as sa
from alembic import op

revision = "131_media_access_class_keys"
down_revision = "130_chat_room_preferences"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("file_store", sa.Column("source_ref", sa.String(512), nullable=True))
    op.execute("UPDATE file_store SET source_ref = key WHERE key IS NOT NULL")
    op.create_index("ix_file_store_source_ref", "file_store", ["source_ref"])

    op.create_table(
        "media_relocation",
        sa.Column("old_key", sa.String(512), primary_key=True),
        sa.Column("new_key", sa.String(512), nullable=False, unique=True),
        # planned -> copied(객체가 새 자리에 있다) -> switched(DB 가 새 키를 가리킨다)
        sa.Column("state", sa.String(16), nullable=False, server_default="planned"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("media_relocation")
    op.drop_index("ix_file_store_source_ref", table_name="file_store")
    op.drop_column("file_store", "source_ref")
