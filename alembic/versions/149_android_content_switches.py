"""안드로이드 노출 스위치 셋(2026-10-21 대표 지시).

왜: 안드로이드를 웹과 같게 연다. 성인 등급 캐릭터·쇼츠·게시글은 잠금(본인인증 안내)으로 싣고
본인인증 성인에게 연다. 켜지 않은 캐릭터·탐색 영상 없는 캐릭터도 웹처럼 목록에 띄운다. 심사를
피하려는 스위치가 아니다 — 심사 빌드에도 그대로 보이고, 스위치는 내보내는 시점만 정한다.

- `android.adult_content_enabled`(공개, "false"): 안드로이드를 성인 축에서 웹과 같게 둔다.
- `android.all_characters_enabled`(공개, "true"): 안드로이드 목록·탐색에 웹처럼 모든 캐릭터를
  띄운다(`character.hidden_ids` 는 계속 뺀다). 배포하면 바로 켜진다 — 끄려면 "false".
- `android.identity_verification`(공개, "false"): 안드로이드 앱 본인인증 진입점. iOS 는
  `app.identity_verification` 을 계속 읽는다(두 앱의 심사 시점을 따로 두려고 나눴다).

운영자가 먼저 넣어 둔 값은 덮지 않는다.

되돌리기: downgrade 는 이 세 행을 지운다. 행이 없으면 서버·앱 모두 꺼짐으로 읽는다(오늘 동작).
급하면 값만 "false" 로 바꾼다(30초 안에 반영).

Revision ID: 149_android_content_switches
Revises: 148_chat_message_credit
Create Date: 2026-10-21
"""

import sqlalchemy as sa
from alembic import op


revision = "149_android_content_switches"
down_revision = "148_chat_message_credit"
branch_labels = None
depends_on = None


# (key, value, description) — 공개. 설명은 app/services/app_settings.py 선언과 같다.
PUBLIC_KEYS = [
    (
        "android.adult_content_enabled",
        "false",
        "안드로이드에 성인 등급 캐릭터·쇼츠·게시글을 웹처럼 잠금으로 싣고 본인인증 성인에게 연다. false 면 안드로이드에서 뺀다",
    ),
    (
        "android.all_characters_enabled",
        "true",
        "안드로이드 목록·탐색에 웹처럼 켜지 않은 캐릭터와 탐색 영상 없는 캐릭터도 띄운다. false 면 켠 캐릭터만",
    ),
    (
        "android.identity_verification",
        "false",
        "안드로이드 앱에 본인인증(앱 안 KCP) 진입점을 띄운다. iOS 는 app.identity_verification 을 읽는다",
    ),
]


def upgrade() -> None:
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
        if key not in existing
    ]
    if rows:
        op.bulk_insert(table, rows)


def downgrade() -> None:
    conn = op.get_bind()
    for key, _value, _description in PUBLIC_KEYS:
        conn.execute(sa.text("DELETE FROM app_config WHERE key = :key"), {"key": key})
