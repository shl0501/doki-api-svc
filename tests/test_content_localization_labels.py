"""단계 이름 번역표 — 정다온 4단계(FREE_CHAT) '자유 통화'가 다른 언어에서 'Stage 4' 로 떨어지지 않는다."""

from app.services.content_localization import stage_label


def test_free_call_stage_label_is_translated():
    assert stage_label("자유 통화", 4, "ko") == "자유 통화"
    assert stage_label("자유 통화", 4, "en") == "Free call"
    assert stage_label("자유 통화", 4, "ja") == "フリー通話"
    assert stage_label("자유 통화", 4, "hi") == "फ़्री कॉल"
    assert stage_label("자유 통화", 4, "es") == "Llamada libre"


def test_unknown_label_still_falls_back_to_stage_number():
    assert stage_label("이름 없는 단계", 5, "en") == "Stage 5"


def test_boyfriend_stage_and_unknown_locale():
    from app.services.content_localization import stage_label

    assert stage_label("남자친구", 3, "en") == "Boyfriend"
    assert stage_label("남자친구", 3, "yue") == "男朋友"
    assert stage_label("알아가는 중", 1, "en") == "Getting to know each other"
    # 아직 표에 없는 언어도 깨지지 않고 영어 번호로.
    assert stage_label("모르는 이름", 2, "fr") == "Stage 2"


def test_morning_call_copy_covers_every_content_locale():
    # 표에 없는 언어는 KeyError 로 푸시 준비가 실패해 아예 안 나갔다(yue). 모든 콘텐츠 언어를 덮어야 한다.
    from app.models.member.content_locale import SUPPORTED_CONTENT_LOCALES
    from app.services.morning_call.notification_copy import _COPY

    assert set(SUPPORTED_CONTENT_LOCALES) <= set(_COPY)
