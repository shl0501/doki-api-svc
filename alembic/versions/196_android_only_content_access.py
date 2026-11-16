"""콘텐츠·화면 원복을 안드로이드로 한정하고 웹·iOS 설정을 195 이전으로 복구한다."""

# contract-step: 삭제 대상은 195 직전에 없었고 195가 새로 만든 선택 설정 행뿐이다.
# 195 배포는 migrate·서비스 교체 전에 취소되어 현재 194 이미지는 새 콘텐츠 인증 키를 읽지 않는다.
# 195 이미지도 그 키가 없으면 본인인증을 요구한다. 앱 인증 진입점·인기순위는 누락 시 기존 기본값을 쓴다.
# content.segments는 193이 만든 기존 행을 복구하며, 기존 콘텐츠·회원 행은 삭제하지 않는다.
# 이후 운영 변경은 값 비교로 보존하고, 삭제 전 값은 비공개 196 백업에 남겨 downgrade로 복구한다.

import json

import sqlalchemy as sa
from alembic import op

revision = "196_android_only_content_access"
down_revision = "195_legacy_ui_content_access"
branch_labels = None
depends_on = None

BACKUP_KEY = "ops.196_android_only_backup"
PREVIOUS_BACKUP_KEY = "ops.195_legacy_ui_backup"
RESTORE_KEYS = (
    "content.segments", "content.identity_verification_required",
    "app.identity_verification", "home.ranking_enabled",
)
CHANGES = {
    "android.content_identity_verification_required": ("false", True),
    "android.content_cohorts_enabled": ("false", False),
}
TABLE = sa.table(
    "app_config", sa.column("key", sa.String), sa.column("value", sa.Text),
    sa.column("is_public", sa.Boolean), sa.column("description", sa.Text),
)


def _row(bind, key):
    row = bind.execute(sa.select(TABLE).where(TABLE.c.key == key)).mappings().first()
    return dict(row) if row is not None else None


def _replace(bind, key, row):
    if row is None:
        bind.execute(TABLE.delete().where(TABLE.c.key == key))
    elif _row(bind, key) is None:
        bind.execute(TABLE.insert().values(**row))
    else:
        bind.execute(TABLE.update().where(TABLE.c.key == key).values(**row))


def upgrade():
    bind = op.get_bind()
    if _row(bind, BACKUP_KEY) is not None:
        raise RuntimeError("196 rollback backup already exists")
    previous = _row(bind, PREVIOUS_BACKUP_KEY)
    if previous is None:
        raise RuntimeError("195 rollback backup is missing")
    saved = json.loads(previous["value"])
    snapshot = {}
    for key in RESTORE_KEYS:
        current = _row(bind, key)
        # 195 이후 운영자가 바꾼 값은 덮지 않는다.
        if current is None or current["value"] != saved[key]["applied"]:
            continue
        target = saved[key]["before"]
        snapshot[key] = {"before": current, "applied": target}
        _replace(bind, key, target)
    for key, (value, public) in CHANGES.items():
        current = _row(bind, key)
        target = dict(current) if current else {
            "key": key, "is_public": public,
            "description": "2026-11-16 안드로이드 전용 콘텐츠 원복 설정",
        }
        target["value"] = value
        snapshot[key] = {"before": current, "applied": target}
        _replace(bind, key, target)
    bind.execute(TABLE.insert().values(
        key=BACKUP_KEY, value=json.dumps(snapshot, ensure_ascii=False), is_public=False,
        description="196 마이그레이션 이전 설정. downgrade 복구용 비공개 백업",
    ))


def downgrade():
    bind = op.get_bind()
    backup = _row(bind, BACKUP_KEY)
    if backup is None:
        raise RuntimeError("196 rollback backup is missing")
    for key, saved in json.loads(backup["value"]).items():
        if _row(bind, key) == saved["applied"]:
            _replace(bind, key, saved["before"])
    bind.execute(TABLE.delete().where(TABLE.c.key == BACKUP_KEY))
