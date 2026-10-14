"""특별행동 탭 이름·설명(`action.categories`)에 스페인어를 더한다.

왜: 스페인어 계정이 생기면서(141) 앱과 웹이 이 설정에서 현재 언어 문구를 고른다. 스페인어가
없으면 iOS·웹은 한국어로 떨어져 통화 화면 탭에 "애교·장난·포즈"가 그대로 보인다.

운영자가 고친 값은 덮지 않는다. 이미 `es` 가 있으면 그대로 두고, 아는 id(aegyo·touch·allure·
private)에만 스페인어를 넣는다. 값이 JSON 배열이 아니면 손대지 않는다.

Revision ID: 142_action_categories_es
Revises: 141_locale_es
Create Date: 2026-10-15
"""

import json

import sqlalchemy as sa
from alembic import op


revision = "142_action_categories_es"
down_revision = "141_locale_es"
branch_labels = None
depends_on = None

KEY = "action.categories"
SPANISH = {
    "aegyo": ("Ternura", "Reacciones ligeras y tiernas."),
    "touch": ("Travesuras", "Reacciones traviesas que se acercan a ti."),
    "allure": ("Pose", "Poses mirando a la cámara."),
    "private": ("Especial", "Estamos preparando más acciones."),
}


def _load(bind) -> list | None:
    raw = bind.execute(sa.text("SELECT value FROM app_config WHERE key = :key"), {"key": KEY}).scalar()
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    return value if isinstance(value, list) else None


def _save(bind, value: list) -> None:
    bind.execute(
        sa.text("UPDATE app_config SET value = :value WHERE key = :key"),
        {"key": KEY, "value": json.dumps(value, ensure_ascii=False)},
    )


def upgrade() -> None:
    bind = op.get_bind()
    categories = _load(bind)
    if categories is None:
        return
    changed = False
    for item in categories:
        if not isinstance(item, dict) or item.get("id") not in SPANISH:
            continue
        title, description = SPANISH[item["id"]]
        for field, text in (("title", title), ("description", description)):
            table = item.get(field)
            if isinstance(table, dict) and not str(table.get("es") or "").strip():
                table["es"] = text
                changed = True
    if changed:
        _save(bind, categories)


def downgrade() -> None:
    bind = op.get_bind()
    categories = _load(bind)
    if categories is None:
        return
    changed = False
    for item in categories:
        if not isinstance(item, dict) or item.get("id") not in SPANISH:
            continue
        title, description = SPANISH[item["id"]]
        for field, text in (("title", title), ("description", description)):
            table = item.get(field)
            if isinstance(table, dict) and table.get("es") == text:
                del table["es"]
                changed = True
    if changed:
        _save(bind, categories)
