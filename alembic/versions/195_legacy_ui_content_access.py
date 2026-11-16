"""신규 회원 콘텐츠 분기·새 화면을 원복하고 콘텐츠 본인인증 요구를 끈다.

관리자·파일럿 노출과 콘텐츠 등급·구매 권한은 보존한다. 변경 전 설정을 비공개 행에
보관하여 downgrade 때 복구한다. 이후 운영자가 다시 바꾼 값은 복구 시 덮지 않는다.
"""

import json

import sqlalchemy as sa
from alembic import op

revision = "195_legacy_ui_content_access"
down_revision = "194_character_ko_voices_f12_f14"
branch_labels = None
depends_on = None

BACKUP_KEY = "ops.195_legacy_ui_backup"
TABLE = sa.table(
    "app_config", sa.column("key", sa.String), sa.column("value", sa.Text),
    sa.column("is_public", sa.Boolean), sa.column("description", sa.Text),
)
CHANGES = {
    "android.home_enabled": ("false", True),
    "home.ranking_enabled": ("false", False),
    "android.shorts_v2_enabled": ("false", True),
    "android.shorts_play_first_enabled": ("false", True),
    "android.home_member_ids": ("", False),
    "android.shorts_v2_member_ids": ("", False),
    "android.shorts_play_first_member_ids": ("", False),
    "android.identity_verification": ("false", True),
    "app.identity_verification": ("false", True),
    "content.identity_verification_required": ("false", True),
}


def _row(bind, key):
    row = bind.execute(sa.select(TABLE).where(TABLE.c.key == key)).mappings().first()
    return dict(row) if row is not None else None


def upgrade():
    bind = op.get_bind()
    if _row(bind, BACKUP_KEY) is not None:
        raise RuntimeError("195 rollback backup already exists")
    segment_row = _row(bind, "content.segments")
    segments = json.loads(segment_row["value"]) if segment_row else {}
    if not isinstance(segments, dict):
        raise ValueError("content.segments must be an object")
    for kind in ("characters", "shorts"):
        if kind in segments:
            if not isinstance(segments[kind], dict):
                raise ValueError(f"content.segments.{kind} must be an object")
            segments[kind] = {k: v for k, v in segments[kind].items() if v not in ("new", "existing")}
    segments.pop("new_member_since", None)
    segments.pop("new_member_ids", None)
    changes = dict(CHANGES)
    changes["content.segments"] = (json.dumps(segments, ensure_ascii=False), False)
    snapshot = {}
    for key, (value, public) in changes.items():
        before = _row(bind, key)
        snapshot[key] = {"before": before, "applied": value}
        if before is None:
            bind.execute(TABLE.insert().values(
                key=key, value=value, is_public=public,
                description="2026-11-16 콘텐츠·화면 원복 설정",
            ))
        else:
            bind.execute(TABLE.update().where(TABLE.c.key == key).values(value=value))
    bind.execute(TABLE.insert().values(
        key=BACKUP_KEY, value=json.dumps(snapshot, ensure_ascii=False), is_public=False,
        description="195 마이그레이션 이전 설정. downgrade 복구용 비공개 백업",
    ))


def downgrade():
    bind = op.get_bind()
    backup = _row(bind, BACKUP_KEY)
    if backup is None:
        raise RuntimeError("195 rollback backup is missing")
    for key, saved in json.loads(backup["value"]).items():
        current = _row(bind, key)
        if current is None or current["value"] != saved["applied"]:
            continue
        if saved["before"] is None:
            bind.execute(TABLE.delete().where(TABLE.c.key == key))
        else:
            bind.execute(TABLE.update().where(TABLE.c.key == key).values(**saved["before"]))
    bind.execute(TABLE.delete().where(TABLE.c.key == BACKUP_KEY))
