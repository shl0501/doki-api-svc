"""사업자 정보의 언어별 문구.

값(상호·주소·번호)은 법에 적힌 그대로 두고 **항목명만** 언어에 맞춘다. 앱이 한국어 항목명을
언어별 표로 바꾸던 일을 서버로 옮겼다 — 항목을 고치거나 언어를 더할 때 앱을 다시 내지 않는다.
"""

from __future__ import annotations

#: 한국어 항목명 → 언어별 항목명. 같은 뜻의 옛 이름(상호명·대표자명·대표전화번호)도 받는다.
LABELS: dict[str, dict[str, str]] = {
    "상호": {"en": "Business name", "ja": "事業者名", "hi": "व्यवसाय का नाम", "es": "Razón social", "yue": "公司名稱"},
    "대표자": {"en": "Representative", "ja": "代表者", "hi": "प्रतिनिधि", "es": "Representante", "yue": "代表人"},
    "사업자등록번호": {
        "en": "Business registration no.", "ja": "事業者登録番号", "hi": "व्यवसाय पंजीकरण नंबर",
        "es": "N.º de registro comercial", "yue": "商業登記號碼",
    },
    "통신판매업 신고번호": {
        "en": "Mail-order business registration no.", "ja": "通信販売業届出番号",
        "hi": "ऑनलाइन बिक्री पंजीकरण नंबर", "es": "N.º de registro de venta en línea", "yue": "通訊銷售業申報號碼",
    },
    "사업장 주소": {"en": "Business address", "ja": "事業所所在地", "hi": "व्यवसाय का पता", "es": "Dirección comercial", "yue": "營業地址"},
    "전화": {"en": "Phone", "ja": "電話", "hi": "फ़ोन", "es": "Teléfono", "yue": "電話"},
    "고객지원": {"en": "Support", "ja": "サポート", "hi": "सहायता", "es": "Soporte", "yue": "客戶支援"},
}
ALIASES = {"상호명": "상호", "대표자명": "대표자", "사업장소재지": "사업장 주소", "대표전화번호": "전화"}
LANGUAGES = ("ko", "en", "ja", "hi", "es", "yue")


def localized_company_info(text: str) -> dict[str, str]:
    """「항목: 값」 줄로 된 한국어 사업자 정보를 언어별 문구로 낸다. 모르는 항목명은 그대로 둔다."""
    out: dict[str, str] = {}
    for language in LANGUAGES:
        lines = []
        for line in text.splitlines():
            label, separator, value = line.partition(":")
            if not separator:
                lines.append(line)
                continue
            key = ALIASES.get(label.strip(), label.strip())
            name = label.strip() if language == "ko" else LABELS.get(key, {}).get(language, label.strip())
            lines.append(f"{name}:{value}")
        out[language] = "\n".join(lines)
    return out
