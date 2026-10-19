"""특별행동 네 탭의 기본 표시 이름을 갱신한다.

운영자가 이미 바꾼 문구는 유지한다. 분류 id와 콘텐츠 접근 정책은 바꾸지 않는다.

Revision ID: 146_four_action_tab_labels
Revises: 145_call_video_rate
"""

import json

import sqlalchemy as sa
from alembic import op


revision = "146_four_action_tab_labels"
down_revision = "145_call_video_rate"
branch_labels = None
depends_on = None

KEY = "action.categories"
CHANGES = {
    "touch": {
        "ko": ("장난", "상호작용"),
        "en": ("Playful", "Interaction"),
        "ja": ("いたずら", "インタラクション"),
        "hi": ("शरारत", "इंटरैक्शन"),
        "es": ("Travesuras", "Interacción"),
    },
    "allure": {
        "ko": ("포즈", "매력"),
        "en": ("Pose", "Charm"),
        "ja": ("ポーズ", "魅力"),
        "hi": ("पोज़", "आकर्षण"),
        "es": ("Pose", "Encanto"),
    },
}


def _update(reverse: bool) -> None:
    bind = op.get_bind()
    raw = bind.execute(
        sa.text("SELECT value FROM app_config WHERE key = :key"), {"key": KEY}
    ).scalar()
    if raw is None:
        return
    try:
        categories = json.loads(raw)
    except (TypeError, ValueError):
        return
    if not isinstance(categories, list):
        return
    changed = False
    for item in categories:
        if not isinstance(item, dict):
            continue
        titles = item.get("title")
        if not isinstance(titles, dict):
            continue
        for locale, pair in CHANGES.get(item.get("id"), {}).items():
            old, new = pair if not reverse else pair[::-1]
            if titles.get(locale) == old:
                titles[locale] = new
                changed = True
    if changed:
        bind.execute(
            sa.text("UPDATE app_config SET value = :value WHERE key = :key"),
            {"key": KEY, "value": json.dumps(categories, ensure_ascii=False)},
        )


def upgrade() -> None:
    _update(reverse=False)


def downgrade() -> None:
    _update(reverse=True)
