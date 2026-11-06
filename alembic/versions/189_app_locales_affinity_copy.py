"""앱에 박혀 있던 언어 목록과 호감도 규칙을 서버 설정으로 옮긴다.

- `app.locales`(공개): 앱 언어 선택지. 운영은 지금 앱과 같은 다섯 언어다. dev 는 광둥어(zh-HK)를
  더한다 — dev 에만 광둥어 콘텐츠(chat-svc release·보이스·프로필 카드)가 있다.
- `game.affinity_hidden_after_turns`(공개): 미션 통화에서 이 턴부터 호감도 게이지를 숨긴다. 앱 값 7.
- `game.affinity_categories`(공개): 호감도 항목 이름. 앱 번역과 같은 값에 광둥어를 더했다.

있는 행은 건드리지 않는다. downgrade 는 세 행을 지운다.

Revision ID: 189_app_locales_affinity_copy
Revises: 188_redesign_switches_on
Create Date: 2026-11-03
"""

from __future__ import annotations

import json
import os

import sqlalchemy as sa

from alembic import op

revision = "189_app_locales_affinity_copy"
down_revision = "188_redesign_switches_on"
branch_labels = None
depends_on = None

LOCALES = [
    {"tag": "ko-KR", "label": "한국어", "content_locale": "ko", "device": ["ko"]},
    {"tag": "en-US", "label": "English", "content_locale": "en", "device": ["en"]},
    {"tag": "ja-JP", "label": "日本語", "content_locale": "ja", "device": ["ja"]},
    {"tag": "hi-IN", "label": "हिन्दी", "content_locale": "hi", "device": ["hi"]},
    {"tag": "es-ES", "label": "Español", "content_locale": "es", "device": ["es"]},
]
CANTONESE = {"tag": "zh-HK", "label": "廣東話", "content_locale": "yue", "device": ["zh-HK", "zh-MO", "yue"]}

AFFINITY_CATEGORIES = {
    "INTEREST": {"ko": "관심", "en": "Interest", "ja": "関心", "hi": "रुचि", "es": "Interés", "yue": "興趣"},
    "CARE": {"ko": "배려", "en": "Care", "ja": "思いやり", "hi": "परवाह", "es": "Atención", "yue": "體貼"},
    "CHARM": {"ko": "매력", "en": "Charm", "ja": "魅力", "hi": "आकर्षण", "es": "Encanto", "yue": "魅力"},
    "SINCERITY": {"ko": "진심", "en": "Sincerity", "ja": "本心", "hi": "सच्चाई", "es": "Sinceridad", "yue": "真心"},
    "CERTAINTY": {"ko": "확신", "en": "Certainty", "ja": "確信", "hi": "भरोसा", "es": "Seguridad", "yue": "確信"},
}


def _is_dev() -> bool:
    return "cdn.dev.dokilabs.com" in os.getenv("CDN_BASE_URL", "")


def _rows() -> tuple[tuple[str, str, bool, str], ...]:
    locales = LOCALES + ([CANTONESE] if _is_dev() else [])
    return (
        ("app.locales", json.dumps(locales, ensure_ascii=False), True,
         '앱 언어 선택지(JSON 배열, 이 순서). [{"tag","label","content_locale","device":[폰 언어 규칙]}]. SUPPORTED_UI_LOCALES 안의 언어만'),
        ("game.affinity_hidden_after_turns", "7", True,
         "미션 통화에서 이 턴부터 호감도 게이지를 숨긴다(마지막 고백 전 긴장). game.call_turn_limit 와 같이 본다"),
        ("game.affinity_categories", json.dumps(AFFINITY_CATEGORIES, ensure_ascii=False), True,
         '호감도 항목 이름(JSON). {"INTEREST": {"ko": "관심", "en": "Interest", ...}}. 없는 항목은 앱이 숫자만 보인다'),
    )


def upgrade() -> None:
    table = sa.table(
        "app_config",
        sa.column("key", sa.String),
        sa.column("value", sa.Text),
        sa.column("is_public", sa.Boolean),
        sa.column("description", sa.Text),
    )
    conn = op.get_bind()
    for key, value, public, description in _rows():
        if conn.execute(sa.text("SELECT 1 FROM app_config WHERE key = :key"), {"key": key}).first() is None:
            op.bulk_insert(table, [{"key": key, "value": value, "is_public": public, "description": description}])


def downgrade() -> None:
    for key, *_ in _rows():
        op.execute(sa.text("DELETE FROM app_config WHERE key = :key").bindparams(key=key))
