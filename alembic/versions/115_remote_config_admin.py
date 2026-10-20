"""앱에 박혀 있던 운영 값을 `app_config` 로 옮기고, 유료 콘텐츠를 앱 수정 없이 다루는 칸을 단다.

왜: 앱(iOS·Android)은 값 하나를 바꾸려 해도 새 빌드와 스토어 재심사가 필요하다. 턴 수·게스트
한도·여자친구 단계·탐색 순서·행동 분류 이름(App Store 반려로 이미 한 번 바꿨다) 같은 값은 앱이
서버에서 읽게 하고, 그 값은 여기서 **오늘 앱에 박힌 값 그대로** 넣는다 — 배포해도 화면이 바뀌지
않는다. 바꿀 때는 이 표만 고친다.

유료 콘텐츠는 운영 API(`/api/v1/admin/content`)로 유료·무료·가격·숨김을 바꾼다. 그러려면:

- `shorts.is_active`, `gallery.is_active`: 지우지 않고 내린다. 산 사람의 권한·좋아요 기록이
  남아야 하고, 실수로 내렸을 때 되돌릴 수 있어야 한다.
- `character_action.credit_price`: 특별행동마다 가격. 비어 있으면 전역 `price.call_action_cost`.

통화 가격(`price.call_credit_cost` 등)은 넣지 않는다. 서버는 통화에 크레딧을 받지 않는다 —
값을 넣으면 받지도 않는 가격이 화면에 뜬다. (2026-10-21: 서버가 통화에 크레딧을 받게 되면서
147_call_credit_billing 이 이 행들을 넣는다.)

Revision ID: 115_remote_config_admin
Revises: 114_member_preferred_locale_hi
Create Date: 2026-10-05
"""

import json

import sqlalchemy as sa
from alembic import op


revision = "115_remote_config_admin"
down_revision = "114_member_preferred_locale_hi"
branch_labels = None
depends_on = None


ACTION_CATEGORIES = [
    {
        "id": "aegyo",
        "title": {"ko": "애교", "en": "Cute", "ja": "かわいい仕草", "hi": "प्यारी अदा"},
        "description": {
            "ko": "가볍고 귀여운 반응을 볼 수 있어요.",
            "en": "Light, cute reactions.",
            "ja": "軽くてかわいい反応が見られます。",
            "hi": "हल्की, प्यारी प्रतिक्रियाएँ।",
        },
    },
    {
        "id": "touch",
        "title": {"ko": "장난", "en": "Playful", "ja": "いたずら", "hi": "शरारत"},
        "description": {
            "ko": "장난스럽게 다가오는 반응이에요.",
            "en": "Playful reactions coming your way.",
            "ja": "いたずらっぽく近づく反応です。",
            "hi": "शरारती अंदाज़ में पास आने वाली प्रतिक्रियाएँ।",
        },
    },
    {
        "id": "allure",
        "title": {"ko": "포즈", "en": "Pose", "ja": "ポーズ", "hi": "पोज़"},
        "description": {
            "ko": "카메라를 보며 짓는 포즈예요.",
            "en": "Poses for the camera.",
            "ja": "カメラを見ながらのポーズです。",
            "hi": "कैमरे की ओर देखते हुए पोज़।",
        },
    },
    {
        "id": "private",
        "title": {"ko": "스페셜", "en": "Special", "ja": "スペシャル", "hi": "स्पेशल"},
        "description": {
            "ko": "더 많은 행동을 준비하고 있어요.",
            "en": "More actions are on the way.",
            "ja": "もっと多くの動きを準備しています。",
            "hi": "और भी एक्शन जल्द आ रहे हैं।",
        },
    },
]

# 웹은 기준이 다르다(브라우저 마이크 레벨). 하나로 묶으면 배포 순간 웹의 감지가 바뀐다.
VOICE_GATE_WEB = {
    "open_level": 500,
    "open_level_speaking": 1800,
    "silence_close_ms": 1800,
    "min_speech_ms": 350,
    "max_speech_ms": 45000,
}

VOICE_GATE = {
    "open_level": 380,
    "open_level_speaking": 1800,
    "silence_close_ms": 1000,
    "min_speech_ms": 200,
    "max_speech_ms": 45000,
    "noise_floor": 180,
}

# (key, value, description) — 전부 공개(앱이 읽는다). 값은 오늘 앱에 박힌 값.
PUBLIC_KEYS = [
    ("game.call_turn_limit", "10", "미션 통화 한 판의 턴 수. 앱이 남은 턴과 안내 문구에 쓴다"),
    ("game.guest_call_turn_limit", "3", "게스트가 앱 전체에서 보낼 수 있는 통화 턴 수. 앱이 센다"),
    ("game.girlfriend_stage", "3", "이 단계에 이르면 여자친구다(채팅·모닝콜·옷장이 열린다)"),
    ("explore.preferred_order", "2,5,8", "탐색에서 앞에 세울 캐릭터 id(쉼표 구분, 이 순서). 나머지는 서버 순서"),
    ("app.min_version.ios", "0", "iOS 최소 버전. 이보다 낮으면 업데이트를 강제한다. 0 이면 막지 않는다"),
    ("app.min_version.android", "0", "Android 최소 버전. 이보다 낮으면 업데이트를 강제한다. 0 이면 막지 않는다"),
    ("voice.gate", json.dumps(VOICE_GATE), "앱(iOS·Android) 음성 입력 감지 기준(JSON)"),
    ("voice.gate.web", json.dumps(VOICE_GATE_WEB), "웹 음성 입력 감지 기준(JSON). 앱과 기준이 다르다"),
    (
        "action.categories",
        json.dumps(ACTION_CATEGORIES, ensure_ascii=False),
        "특별행동 탭(JSON 배열, 표시 순서). id 는 character_action.action_category 와 같다",
    ),
]

# 이미 있는 비공개 값 — 요금·환불 안내 문구를 앱이 계산하도록 공개로 돌린다.
MAKE_PUBLIC = ["credit.paid_expire_months", "payment.self_cancel_days"]


def upgrade() -> None:
    op.add_column(
        "shorts",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "gallery",
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "character_action",
        sa.Column("credit_price", sa.Integer(), nullable=True),
    )

    table = sa.table(
        "app_config",
        sa.column("key", sa.String),
        sa.column("value", sa.Text),
        sa.column("is_public", sa.Boolean),
        sa.column("description", sa.Text),
    )
    conn = op.get_bind()
    existing = {row[0] for row in conn.execute(sa.text("SELECT key FROM app_config"))}
    rows = [
        {"key": key, "value": value, "is_public": True, "description": description}
        for key, value, description in PUBLIC_KEYS
        if key not in existing  # 운영자가 먼저 넣어 둔 값은 덮지 않는다
    ]
    if rows:
        op.bulk_insert(table, rows)
    for key in MAKE_PUBLIC:
        conn.execute(
            sa.text("UPDATE app_config SET is_public = true WHERE key = :key"), {"key": key}
        )


def downgrade() -> None:
    conn = op.get_bind()
    for key in MAKE_PUBLIC:
        conn.execute(
            sa.text("UPDATE app_config SET is_public = false WHERE key = :key"), {"key": key}
        )
    for key, _value, _description in PUBLIC_KEYS:
        conn.execute(sa.text("DELETE FROM app_config WHERE key = :key"), {"key": key})
    op.drop_column("character_action", "credit_price")
    op.drop_column("gallery", "is_active")
    op.drop_column("shorts", "is_active")
