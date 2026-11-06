"""Account-language notification text for morning calls."""

from app.services.character.profile_fields import localized_profile_fields
from app.services.member.preferences import read_account_locale


_COPY = {
    "ko": ("모닝콜", "좋은 아침! 일어날 시간이야.", "부재중 모닝콜 · {name}", "모닝콜을 놓쳤어요."),
    "en": ("Morning call", "Good morning! Time to wake up.", "Missed morning call · {name}", "You missed your morning call."),
    "ja": ("モーニングコール", "おはよう！起きる時間だよ。", "不在着信のモーニングコール · {name}", "モーニングコールに出られませんでした。"),
    "hi": ("मॉर्निंग कॉल", "सुप्रभात! उठने का समय हो गया है।", "छूटी हुई मॉर्निंग कॉल · {name}", "आपकी मॉर्निंग कॉल छूट गई।"),
    "es": ("Llamada matutina", "¡Buenos días! Es hora de despertar.", "Llamada matutina perdida · {name}", "Perdiste tu llamada matutina."),
    "yue": ("叫醒電話", "早晨！夠鐘起身喇。", "未接叫醒電話 · {name}", "你錯過咗叫醒電話。"),
}


async def notification_copy(db, member_id: int, character_id: int, fallback_name: str | None):
    account = await read_account_locale(db, member_id)
    locale = account.content_locale if account else "ko"
    fields = await localized_profile_fields(db, [character_id], locale)
    # 표에 없는 언어(새로 연 언어)는 영어로 — KeyError 로 푸시 준비가 실패해 아예 안 나가던 일(2026-11-07 yue)을 막는다.
    generic_name, ring_body, missed_title, missed_body = _COPY.get(locale, _COPY["en"])
    name = fields.get(character_id, {}).get("name") or fallback_name or generic_name
    return name, ring_body, missed_title.format(name=name), missed_body
