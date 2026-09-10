"""미디어 객체 키에 서비스 최상위 접두사 `api-svc/` 를 붙인다.

환경의 미디어 버킷은 하나이고, 서비스는 버킷이 아니라 최상위 접두사로 갈린다 —
접두사는 메타데이터를 소유한 서비스 이름이다(infra v3/006, ADR-0007). 이 서비스의
객체(`characters/...`, `tts/...`)는 전부 `api-svc/` 아래로 옮겨졌다.

`file_store.key` 가 조회의 진실이므로 DB 의 키를 함께 바꾼다. 객체는 이 마이그레이션이
돌기 전에 새 키로 복사돼 있어야 한다(v3/006 §순서: 복사 → 배포 → 드레인 → 옛 접두사 삭제).
옛 접두사가 CDN 에서 아직 읽히므로 옛 태스크가 새 키를 내도 404 는 없다.

멱등: 이미 `api-svc/` 로 시작하는 행은 건드리지 않는다. downgrade 는 접두사를 떼지만,
옛 접두사의 객체가 이미 지워졌다면 키만 되돌아가고 파일은 없다.

Revision ID: 058_file_store_service_prefix
Revises: 057_drop_stage_opening_columns
Create Date: 2026-09-07
"""

import sqlalchemy as sa
from alembic import op

revision = "058_file_store_service_prefix"
down_revision = "057_drop_stage_opening_columns"
branch_labels = None
depends_on = None

PREFIX = "api-svc/"
#: 옛 루트 배치의 접두사. 이 둘만 이 서비스 소유였다.
LEGACY_ROOTS = ("characters/", "tts/")


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE file_store SET key = :prefix || key "
            "WHERE key NOT LIKE :owned "
            "AND (key LIKE :characters OR key LIKE :tts)"
        ).bindparams(
            prefix=PREFIX,
            owned=f"{PREFIX}%",
            characters=f"{LEGACY_ROOTS[0]}%",
            tts=f"{LEGACY_ROOTS[1]}%",
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE file_store SET key = substr(key, :cut) WHERE key LIKE :owned"
        ).bindparams(cut=len(PREFIX) + 1, owned=f"{PREFIX}%")
    )
