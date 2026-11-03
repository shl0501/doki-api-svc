"""계정 언어와 저작 콘텐츠 언어에 홍콩 광둥어(zh-HK / yue)를 더하고, 특별행동 탭 이름에 광둥어를 넣는다.

왜: 홍콩 사용자에게 광둥어 화면·콘텐츠·통화를 연다. 계정 선택(preferred_locale)은 zh-HK, 콘텐츠 축(프로필
카드·만남 전 이야기)과 chat-svc 콘텐츠 언어·voice-svc Voice 언어는 yue 다. 141(es) 와 142(es 탭 이름)를 한 번에
한 모양이다 — 운영자가 이미 적은 yue 문구는 덮지 않는다. 광둥어 설정이나 콘텐츠가 남아 있으면 downgrade 를
거절한다.

Revision ID: 176_locale_zh_hk
Revises: 175_shorts_play_first_on
Create Date: 2026-11-03
"""

import json

import sqlalchemy as sa
from alembic import op


revision = "176_locale_zh_hk"
down_revision = "175_shorts_play_first_on"
branch_labels = None
depends_on = None

PREFERRED = ("ko-KR", "en-US", "ja-JP", "hi-IN", "es-ES")
CONTENT = ("ko", "en", "ja", "hi", "es")
CONTENT_CHECKS = (
    ("character_profile_card", "locale", "ck_character_profile_card_locale"),
    ("character_stage_intro_panel", "locale", "ck_stage_intro_panel_locale"),
)
KEY = "action.categories"
CANTONESE = {
    "aegyo": ("可愛", "輕鬆可愛嘅反應。"),
    "touch": ("互動", "俏皮互動等緊你。"),
    "allure": ("魅力", "對住鏡頭擺姿勢。"),
    "private": ("特別", "更多動作即將推出。"),
}


def _in(values: tuple[str, ...]) -> str:
    return ", ".join(f"'{value}'" for value in values)


def _locale_checks(preferred: tuple[str, ...], content: tuple[str, ...]) -> None:
    op.drop_constraint("ck_member_preferred_locale", "member", type_="check")
    op.create_check_constraint(
        "ck_member_preferred_locale",
        "member",
        f"preferred_locale IS NULL OR preferred_locale IN ({_in(preferred)})",
    )
    for table, column, constraint in CONTENT_CHECKS:
        op.drop_constraint(constraint, table, type_="check")
        op.create_check_constraint(constraint, table, f"{column} IN ({_in(content)})")


def _load(bind) -> list | None:
    raw = bind.execute(sa.text("SELECT value FROM app_config WHERE key = :key"), {"key": KEY}).scalar()
    if raw is None:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, list) else None


def _save(bind, value: list) -> None:
    bind.execute(
        sa.text("UPDATE app_config SET value = :value WHERE key = :key"),
        {"key": KEY, "value": json.dumps(value, ensure_ascii=False)},
    )


def _action_labels(*, add: bool) -> None:
    bind = op.get_bind()
    categories = _load(bind)
    if categories is None:
        return
    changed = False
    for item in categories:
        if not isinstance(item, dict) or item.get("id") not in CANTONESE:
            continue
        title, description = CANTONESE[item["id"]]
        for field, text in (("title", title), ("description", description)):
            table = item.get(field)
            if not isinstance(table, dict):
                continue
            if add and not str(table.get("yue") or "").strip():
                table["yue"] = text
                changed = True
            elif not add and table.get("yue") == text:
                del table["yue"]
                changed = True
    if changed:
        _save(bind, categories)


def upgrade() -> None:
    _locale_checks(PREFERRED + ("zh-HK",), CONTENT + ("yue",))
    _action_labels(add=True)


def downgrade() -> None:
    bind = op.get_bind()
    if bind.exec_driver_sql("SELECT EXISTS (SELECT 1 FROM member WHERE preferred_locale = 'zh-HK')").scalar():
        raise RuntimeError("zh-HK preferences must be migrated before downgrade")
    for table, column, _ in CONTENT_CHECKS:
        if bind.exec_driver_sql(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE {column} = 'yue')").scalar():
            raise RuntimeError("Cantonese content must be migrated before downgrade")
    _action_labels(add=False)
    _locale_checks(PREFERRED, CONTENT)
