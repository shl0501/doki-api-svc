"""앱 문구 중 광둥어(yue)가 빠진 12개를 화면 문구표(ui.copy)에 채운다.

왜: 앱 언어 전수 점검(2026-11-07)에서 크레딧 충전 결과 안내·고백 확인·게스트 통화 한도·사진 대화 스토리의
문구가 광둥어에서 영어로 나왔다. 앱(frontend #258)이 이 문구들을 서버 문구표에서 먼저 찾게 바뀌므로 yue 를
여기서 넣는다. 열쇠는 안드로이드 코드의 한국어 원문이다. 다른 언어는 앱 번역표가 이미 갖고 있어 넣지 않는다.

이미 있는 값은 덮지 않는다. downgrade 는 이 파일이 넣은 값과 같은 값만 지운다.

Revision ID: 192_ui_copy_yue_gaps
Revises: 191_category_labels_yue
Create Date: 2026-11-07
"""

import json

import sqlalchemy as sa
from alembic import op


revision = "192_ui_copy_yue_gaps"
down_revision = "191_category_labels_yue"
branch_labels = None
depends_on = None

KEY = "ui.copy"

COPY = {
    "{n}번의 대화를 모두 사용했어요.\n이제 마음을 전해 보세요.": {
        "yue": "{n}次對話已經用晒。\n係時候講出你嘅心意喇。"
    },
    "게스트는 {limit}번까지 통화할 수 있어요.\n로그인하면 이어서 대화할 수 있어요.": {
        "yue": "訪客最多可以通話{limit}次。\n登入之後就可以繼續傾。"
    },
    "{n} 크레딧이 충전됐어요.": {
        "yue": "已增值 {n} 點數。"
    },
    "결제가 확인되는 중이에요. 완료되면 크레딧이 자동으로 충전돼요.": {
        "yue": "付款確認緊。完成之後點數會自動增值。"
    },
    "결제를 취소했어요.": {
        "yue": "已取消付款。"
    },
    "결제하지 못했어요. 잠시 후 다시 시도해 주세요.": {
        "yue": "付款唔成功。請稍後再試。"
    },
    "결제는 완료됐지만 크레딧 지급을 확인하지 못했어요. 앱을 다시 열면 자동으로 다시 시도해요.": {
        "yue": "付款已經完成，但未能確認點數入帳。重新開App時會自動再試。"
    },
    "결제창을 열지 못했어요. 잠시 후 다시 시도해 주세요.": {
        "yue": "開唔到付款畫面。請稍後再試。"
    },
    "상품을 불러오지 못했어요. 잠시 후 다시 시도해 주세요.": {
        "yue": "載入唔到產品。請稍後再試。"
    },
    "지금은 구매할 수 있는 상품이 없어요. 잠시 후 다시 시도해 주세요.": {
        "yue": "而家冇可以購買嘅產品。請稍後再試。"
    },
    "지금": {
        "yue": "而家"
    },
    "{name}의 프로필 사진을 눌러 보세요": {
        "yue": "撳吓{name}嘅頭像"
    }
}


def _load(conn) -> dict:
    row = conn.execute(sa.text("SELECT value FROM app_config WHERE key = :key"), {"key": KEY}).first()
    if row is None:
        raise RuntimeError("ui.copy row is missing; 168_ui_copy must run first")
    try:
        table = json.loads(row[0] or "{}")
    except ValueError as exc:
        raise RuntimeError("ui.copy is not valid JSON; fix it before migrating") from exc
    if not isinstance(table, dict):
        raise RuntimeError("ui.copy must be a JSON object")
    return table


def _save(conn, table: dict) -> None:
    conn.execute(
        sa.text("UPDATE app_config SET value = :value WHERE key = :key"),
        {"key": KEY, "value": json.dumps(table, ensure_ascii=False, sort_keys=True)},
    )


def upgrade() -> None:
    conn = op.get_bind()
    table = _load(conn)
    for source, texts in COPY.items():
        entry = table.get(source)
        if entry is None:
            table[source] = dict(texts)
            continue
        if not isinstance(entry, dict):
            continue  # 운영자가 다른 모양으로 적어 둔 값은 건드리지 않는다
        for language, text in texts.items():
            if not entry.get(language):
                entry[language] = text
    _save(conn, table)


def downgrade() -> None:
    conn = op.get_bind()
    table = _load(conn)
    for source, texts in COPY.items():
        entry = table.get(source)
        if not isinstance(entry, dict):
            continue
        for language, text in texts.items():
            if entry.get(language) == text:
                del entry[language]
        if not entry:
            del table[source]
    _save(conn, table)
