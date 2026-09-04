"""저장된 오프닝 오디오 URL 의 호스트를 이 환경의 CDN 으로 맞춘다.

미디어 버킷·CDN 이 환경별로 갈렸다(infra v3/005). 미디어 URL 은 원래 응답 시점에
`storage.public_url(file_store.key)` 로 조립되므로 DB 에 호스트가 없고 환경을 따라온다.
`character_stage.opening_audio_url` 만 예외다 — `scripts/build_opening_audio.py` 가 조립된
절대 URL 을 그대로 저장한다(046). 그래서 이 컬럼만 옛 CDN 호스트를 들고 남았다.

이 환경의 CDN_BASE_URL 로 호스트만 바꾼다. 경로·쿼리는 그대로다(키 규약은 안 바뀌었다 —
객체를 같은 키로 복사했다). CDN_BASE_URL 이 비어 있으면(로컬에서 CDN 없이) 손대지
않는다. 멱등이다 — 이미 이 환경 호스트면 바뀔 게 없다.

정공법은 컬럼을 키 저장으로 바꾸고 응답 시 조립하는 것이다(ADR-0007 "key 가 진실").
그때까지 시드 로더(`scripts/seed.py` CDN_URL_COLUMNS)와 이 마이그레이션이 같은 규칙으로
값을 환경에 맞춘다.

downgrade 는 없다 — 옛 호스트가 무엇이었는지 DB 는 모른다. 되돌릴 일이면 CDN_BASE_URL 을
옛 값으로 두고 이 마이그레이션의 SQL 을 다시 돌리면 된다.
"""

import sqlalchemy as sa
from alembic import op

from app.config import get_settings

revision = "053_opening_audio_cdn_rehost"
down_revision = "052_character_chapter_mode"
branch_labels = None
depends_on = None

TABLE = "character_stage"
COLUMN = "opening_audio_url"

#: 절대 URL 의 스킴+호스트 — 이 부분만 갈아 끼운다.
_HOST_PATTERN = r"^https?://[^/]+"


def rehost_statement(cdn_base: str):
    """호스트를 `cdn_base` 로 바꾸는 UPDATE. CDN 이 비어 있으면 None(손대지 않는다)."""
    base = cdn_base.strip().rstrip("/")
    if not base:
        return None
    return (
        sa.text(
            f"UPDATE {TABLE} "
            f"SET {COLUMN} = regexp_replace({COLUMN}, :pattern, :base) "
            f"WHERE {COLUMN} ~ :pattern AND {COLUMN} !~ :own"
        )
        .bindparams(pattern=_HOST_PATTERN, base=base, own=f"^{base}(/|$)")
    )


def upgrade() -> None:
    statement = rehost_statement(get_settings().cdn_base_url)
    if statement is None:
        return
    op.execute(statement)


def downgrade() -> None:
    # 옛 호스트를 DB 가 모른다 — 문서 참조.
    pass
