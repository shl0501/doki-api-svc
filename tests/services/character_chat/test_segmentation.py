from app.services.character_chat.segmentation import split_reply


def test_double_newline_splits():
    assert split_reply("문단 하나.\n\n문단 둘.") == ["문단 하나.", "문단 둘."]


def test_single_newline_stays_in_bubble():
    assert split_reply("한 버블\n같은 버블") == ["한 버블\n같은 버블"]


def test_three_plus_newlines_and_whitespace_segments():
    assert split_reply("a\n\n\n\nb\n\n   \n\nc") == ["a", "b", "c"]


def test_segments_are_stripped():
    assert split_reply("  앞뒤 공백  \n\n  둘째  ") == ["앞뒤 공백", "둘째"]


def test_no_break_returns_single_segment():
    assert split_reply("분절 없음") == ["분절 없음"]


def test_all_empty_falls_back_to_original():
    assert split_reply("\n\n\n") == [""]
    assert split_reply("") == [""]
