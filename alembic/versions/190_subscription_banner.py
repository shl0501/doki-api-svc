"""홈 배너를 나라별로 걸 수 있게 하고, 정기결제(월 구독) 출시 배너를 나라별로 건다(2026-11-07 사용자 지시).

- `home_banner.countries`·`excluded_countries`(JSON, 비우면 제한 없음): 보여 줄 나라·뺄 나라(CloudFront 접속 국가).
- 새 캐릭터 배너(강하린·윤서린, ko 딱지 "새 캐릭터")를 끈다 — 사용자 지시. 지우지 않고 is_active=false.
- 월 구독 배너 여섯 줄: 한국 · 일본 · 인도 · 홍콩/마카오 · 스페인어권 · 그 밖의 나라(앞의 나라를 뺀다).
  글자는 여섯 언어를 다 넣고(외국에 있는 한국인도 한국어로 본다), 그 나라 말에만 그 나라에 맞춘 문구를 쓴다.
  가격·숫자는 적지 않는다(화면 가격 안내 금지 원칙). 누르면 `subscription`(구독 화면) — 이 종류를 모르는
  옛 앱은 눌러도 아무 일도 하지 않는다.

되돌리기: downgrade 가 구독 배너를 지우고, 새 캐릭터 배너를 다시 켜고, 두 칸을 없앤다.

Revision ID: 190_subscription_banner
Revises: 189_app_locales_affinity_copy
Create Date: 2026-11-07
"""

from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "190_subscription_banner"
down_revision = "189_app_locales_affinity_copy"
branch_labels = None
depends_on = None

LINK_TYPE = "subscription"
NEW_CHARACTER_BADGE = "새 캐릭터"
CDN = "https://cdn.dev.dokilabs.com/api-svc/public/characters"
IMAGES = {
    "haeun": f"{CDN}/5/868a30676f3b467889433ce139c92c57/thumb.jpg",
    "jian": f"{CDN}/8/5b4bf0e243cf4536bea8cb0071cb2979/thumb.jpg",
    "seoyeon": f"{CDN}/2/7a50a1906c22433aa4dff486710cf210/thumb.jpg",
    "gyuri": f"{CDN}/9/1903a0ffa08042c18476dd7981d2c641/thumb.jpg",
    "jiwoo": f"{CDN}/11/3dc7f0348bd948f89d3edce53db01c8f/thumb.jpg",
}

BASE = {
    "ko": {"badge": "정기결제 오픈", "title": "월 구독으로 매일 만나요", "subtitle": "통화·문자를 매일 넉넉하게"},
    "en": {"badge": "Subscription is here", "title": "See them every day with a monthly plan", "subtitle": "Daily calls and messages included"},
    "ja": {"badge": "サブスク開始", "title": "月額プランで毎日会える", "subtitle": "通話もメッセージも毎日たっぷり"},
    "hi": {"badge": "सब्सक्रिप्शन आ गया", "title": "मासिक प्लान से हर दिन मिलें", "subtitle": "रोज़ कॉल और मैसेज शामिल"},
    "es": {"badge": "Ya hay suscripción", "title": "Con el plan mensual, cada día juntos", "subtitle": "Llamadas y mensajes diarios incluidos"},
    "yue": {"badge": "月費計劃登場", "title": "用月費計劃日日見面", "subtitle": "每日通話同訊息都包埋"},
}

SPANISH = ["ES", "MX", "AR", "CO", "CL", "PE", "VE", "EC", "GT", "CU", "BO", "DO", "HN", "PY", "SV", "NI", "CR", "PA", "UY", "PR"]

#: (나라, 그림, 그 나라 말 문구 덮어쓰기)
GROUPS = [
    (["KR"], "haeun", {"ko": {"badge": "정기결제 오픈", "title": "매일 통화하는 사이, 월 구독으로", "subtitle": "매달 자동 결제 · 언제든 해지"}}),
    (["JP"], "jian", {"ja": {"badge": "サブスク開始", "title": "毎日おしゃべりするなら月額プラン", "subtitle": "いつでも解約できます"}}),
    (["IN"], "seoyeon", {
        "hi": {"badge": "सब्सक्रिप्शन आ गया", "title": "रोज़ बात करें, हर महीने बचत करें", "subtitle": "हर दिन कॉल और मैसेज"},
        "en": {"badge": "Subscription is here", "title": "Talk every day, save every month", "subtitle": "Daily calls and messages included"},
    }),
    (["HK", "MO"], "gyuri", {"yue": {"badge": "月費計劃登場", "title": "日日傾偈，月費更抵", "subtitle": "隨時取消"}}),
    (SPANISH, "jiwoo", {"es": {"badge": "Ya hay suscripción", "title": "Habla cada día con el plan mensual", "subtitle": "Cancela cuando quieras"}}),
]


def _banners() -> list[dict]:
    rows = []
    covered: list[str] = []
    for order, (countries, image, local) in enumerate(GROUPS):
        rows.append({
            "texts": {**BASE, **local}, "image_url": IMAGES[image],
            "countries": countries, "excluded_countries": None, "sort_order": -10 + order,
        })
        covered += countries
    rows.append({
        "texts": dict(BASE), "image_url": IMAGES["haeun"],
        "countries": None, "excluded_countries": covered, "sort_order": -10 + len(GROUPS),
    })
    return rows


def _json_type():
    return sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.add_column("home_banner", sa.Column("countries", _json_type(), nullable=True))
    op.add_column("home_banner", sa.Column("excluded_countries", _json_type(), nullable=True))
    conn = op.get_bind()

    for banner_id, texts in conn.execute(sa.text("SELECT id, texts FROM home_banner")).all():
        texts = json.loads(texts) if isinstance(texts, str) else (texts or {})
        if (texts.get("ko") or {}).get("badge") == NEW_CHARACTER_BADGE:
            conn.execute(sa.text("UPDATE home_banner SET is_active = false WHERE id = :id"), {"id": banner_id})

    if conn.execute(sa.text("SELECT 1 FROM home_banner WHERE link_type = :t"), {"t": LINK_TYPE}).first():
        return
    table = sa.table(
        "home_banner",
        sa.column("texts", _json_type()),
        sa.column("image_url", sa.Text),
        sa.column("link_type", sa.String),
        sa.column("link_value", sa.Text),
        sa.column("countries", _json_type()),
        sa.column("excluded_countries", _json_type()),
        sa.column("sort_order", sa.Integer),
        sa.column("is_active", sa.Boolean),
    )
    op.bulk_insert(table, [{**row, "link_type": LINK_TYPE, "link_value": None, "is_active": True} for row in _banners()])


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text("DELETE FROM home_banner WHERE link_type = :t"), {"t": LINK_TYPE})
    for banner_id, texts in conn.execute(sa.text("SELECT id, texts FROM home_banner")).all():
        texts = json.loads(texts) if isinstance(texts, str) else (texts or {})
        if (texts.get("ko") or {}).get("badge") == NEW_CHARACTER_BADGE:
            conn.execute(sa.text("UPDATE home_banner SET is_active = true WHERE id = :id"), {"id": banner_id})
    op.drop_column("home_banner", "excluded_countries")
    op.drop_column("home_banner", "countries")
