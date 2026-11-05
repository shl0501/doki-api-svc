"""관계 호칭(남자친구·연인) 화면 문구를 화면 문구표(ui.copy)에 싣는다 — 6개 언어(ko·en·ja·hi·es·yue).

왜: 캐릭터 응답에 관계 호칭 `partner`(girlfriend/boyfriend)가 실리면서, 남자 캐릭터 화면은 「여자친구」 대신
「남자친구」, 성별이 섞인 목록(MY·모닝콜)은 「연인」 문구를 쓴다(2026-11-06). 새 한국어 열쇠 19개에 앱에 번역이
없는 광둥어(yue)를 서버에서 채우고, en·ja·hi·es 는 안드로이드 앱 번역표와 같은 값을 실어 화면이 바뀌지 않게 한다.
열쇠는 안드로이드 코드의 한국어 원문이다.

이미 있는 값은 덮지 않는다 — 열쇠가 있으면 비어 있는 언어만 채운다. downgrade 는 이 파일이 넣은 값과 같은 언어
값만 지우고, 그래서 빈 항목이 된 열쇠는 뺀다.

Revision ID: 186_partner_ui_copy
Revises: 185_ui_copy_yue
Create Date: 2026-11-06
"""

import json

import sqlalchemy as sa
from alembic import op


revision = "186_partner_ui_copy"
down_revision = "185_ui_copy_yue"
branch_labels = None
depends_on = None

KEY = "ui.copy"

COPY = {
    "남자친구": {
        "ko": "남자친구",
        "en": "Boyfriend",
        "ja": "彼氏",
        "hi": "बॉयफ़्रेंड",
        "es": "Novio",
        "yue": "男朋友"
    },
    "남자친구 만들기": {
        "ko": "남자친구 만들기",
        "en": "Become a couple",
        "ja": "彼氏にする",
        "hi": "रिश्ता शुरू करें",
        "es": "Ser pareja",
        "yue": "成為男朋友"
    },
    "남자친구와 통화하기": {
        "ko": "남자친구와 통화하기",
        "en": "Call your boyfriend",
        "ja": "彼氏と通話する",
        "hi": "अपने बॉयफ़्रेंड को कॉल करें",
        "es": "Llama a tu novio",
        "yue": "同男朋友通話"
    },
    "남자친구가 되면 채팅할 수 있어요": {
        "ko": "남자친구가 되면 채팅할 수 있어요",
        "en": "Chat unlocks once you become a couple",
        "ja": "彼氏になるとチャットできます。",
        "hi": "कपल बनने पर चैट खुलती है",
        "es": "El chat se desbloquea cuando sean pareja",
        "yue": "成為男朋友之後就可以聊天"
    },
    "남자친구가 되면 너에게만 보여줄게": {
        "ko": "남자친구가 되면 너에게만 보여줄게",
        "en": "Become a couple to unlock these posts",
        "ja": "彼氏になったら、君だけに見せるよ",
        "hi": "इन पोस्ट को खोलने के लिए कपल बनें",
        "es": "Sean pareja para desbloquear estas publicaciones",
        "yue": "做咗你男朋友，就淨係俾你睇"
    },
    "남자친구가 되어라": {
        "ko": "남자친구가 되어라",
        "en": "Make him your boyfriend",
        "ja": "彼氏になってもらおう",
        "hi": "उसे अपना बॉयफ़्रेंड बनाइए",
        "es": "Haz que sea tu novio",
        "yue": "令佢成為你男朋友"
    },
    "남자친구가 되면 특별 행동이 열려요": {
        "ko": "남자친구가 되면 특별 행동이 열려요",
        "en": "Special actions unlock once he's your boyfriend",
        "ja": "彼氏になると特別アクションが解放されます",
        "hi": "बॉयफ़्रेंड बनने पर स्पेशल एक्शन खुलेंगे",
        "es": "Las acciones especiales se desbloquean cuando sea tu novio",
        "yue": "成為男朋友之後會解鎖特別動作"
    },
    "남자친구가 되면 열려요": {
        "ko": "남자친구가 되면 열려요",
        "en": "Unlocks once he's your boyfriend",
        "ja": "彼氏になると解放されます",
        "hi": "बॉयफ़्रेंड बनने पर खुलेगा",
        "es": "Se desbloquea cuando sea tu novio",
        "yue": "成為男朋友之後解鎖"
    },
    "남자친구가 되었어요": {
        "ko": "남자친구가 되었어요",
        "en": "He's now your boyfriend",
        "ja": "彼氏になりました",
        "hi": "वह अब आपका बॉयफ़्रेंड है",
        "es": "Ahora es tu novio",
        "yue": "成為咗男朋友"
    },
    "남자친구가 되었어요.\n서로의 하루에 조금 더 가까이.": {
        "ko": "남자친구가 되었어요.\n서로의 하루에 조금 더 가까이.",
        "en": "He's your boyfriend now.\nA little closer to each other's days.",
        "ja": "彼氏になりました。\nお互いの毎日に、もう少し近く。",
        "hi": "वह अब आपका बॉयफ़्रेंड है।\nएक-दूसरे के दिन के थोड़ा और करीब।",
        "es": "Ahora es tu novio.\nUn poco más cerca en el día a día.",
        "yue": "成為咗男朋友。\n彼此嘅每一日，再貼近啲。"
    },
    "연인": {
        "ko": "연인",
        "en": "Partner",
        "ja": "恋人",
        "hi": "पार्टनर",
        "es": "Pareja",
        "yue": "戀人"
    },
    "내 남자친구": {
        "ko": "내 남자친구",
        "en": "My boyfriends",
        "ja": "私の彼氏",
        "hi": "मेरे बॉयफ़्रेंड",
        "es": "Mis novios",
        "yue": "我嘅男朋友"
    },
    "내 연인": {
        "ko": "내 연인",
        "en": "My partners",
        "ja": "私の恋人",
        "hi": "मेरे पार्टनर",
        "es": "Mis parejas",
        "yue": "我嘅戀人"
    },
    "아침마다 남자친구가 깨워줘요": {
        "ko": "아침마다 남자친구가 깨워줘요",
        "en": "Wake up to a call from your boyfriend",
        "ja": "毎朝、彼氏が起こしてくれます。",
        "hi": "अपने बॉयफ़्रेंड की कॉल से जागें",
        "es": "Despierta con una llamada de tu novio",
        "yue": "每朝男朋友都會叫醒你"
    },
    "아침마다 연인이 깨워줘요": {
        "ko": "아침마다 연인이 깨워줘요",
        "en": "Wake up to a call from your partner",
        "ja": "毎朝、恋人が起こしてくれます。",
        "hi": "अपने पार्टनर की कॉल से जागें",
        "es": "Despierta con una llamada de tu pareja",
        "yue": "每朝戀人都會叫醒你"
    },
    "남자친구가 되면 신청할 수 있어요": {
        "ko": "남자친구가 되면 신청할 수 있어요",
        "en": "Available once you become a couple",
        "ja": "彼氏になると申し込めます",
        "hi": "कपल बनने के बाद उपलब्ध है",
        "es": "Disponible cuando sean pareja",
        "yue": "成為男朋友之後就可以申請"
    },
    "연인이 되면 신청할 수 있어요": {
        "ko": "연인이 되면 신청할 수 있어요",
        "en": "Available once you become a couple",
        "ja": "恋人になると申し込めます",
        "hi": "कपल बनने के बाद उपलब्ध है",
        "es": "Disponible cuando sean pareja",
        "yue": "成為戀人之後就可以申請"
    },
    "아직 남자친구가 없어요.\n통화로 관계를 올리면 그때부터 신청할 수 있어요.": {
        "ko": "아직 남자친구가 없어요.\n통화로 관계를 올리면 그때부터 신청할 수 있어요.",
        "en": "You don't have a boyfriend yet.\nGrow your relationship through calls to unlock morning calls.",
        "ja": "まだ彼氏がいません。\n通話で関係を深めると申し込めるようになります。",
        "hi": "अभी आपका कोई बॉयफ़्रेंड नहीं है।\nकॉल से रिश्ता आगे बढ़ाएँ, फिर वेक-अप कॉल बुक कर सकेंगे।",
        "es": "Aún no tienes novio.\nHaz crecer su relación con llamadas para desbloquear las llamadas despertador.",
        "yue": "你暫時未有男朋友。\n透過通話提升關係之後就可以申請。"
    },
    "아직 연인이 없어요.\n통화로 관계를 올리면 그때부터 신청할 수 있어요.": {
        "ko": "아직 연인이 없어요.\n통화로 관계를 올리면 그때부터 신청할 수 있어요.",
        "en": "You don't have a partner yet.\nGrow your relationship through calls to unlock morning calls.",
        "ja": "まだ恋人がいません。\n通話で関係を深めると申し込めるようになります。",
        "hi": "अभी आपका कोई पार्टनर नहीं है।\nकॉल से रिश्ता आगे बढ़ाएँ, फिर वेक-अप कॉल बुक कर सकेंगे।",
        "es": "Aún no tienes pareja.\nHaz crecer su relación con llamadas para desbloquear las llamadas despertador.",
        "yue": "你暫時未有戀人。\n透過通話提升關係之後就可以申請。"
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
