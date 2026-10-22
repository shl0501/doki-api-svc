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
