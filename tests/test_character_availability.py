from types import SimpleNamespace

import pytest

from app.services.character import availability


def _chapter(number: int, **overrides):
    defaults = {
        1: ("CHAPTER", "STRANGER", 15),
        2: ("CHAPTER", "ACQUAINTANCE", 15),
        3: ("CHAPTER", "FLIRTING", 15),
    }
    mode, entry_stage, turn_limit = defaults.get(
        number, ("FREE_CHAT", "DATING", None)
    )
    values = {
        "number": number,
        "mode": mode,
        "entry_stage": entry_stage,
        "chapter_slug": None,
        "title": f"{number}장",
        "goal": f"{number}장의 목표",
        "turn_limit": turn_limit,
        "chat_chapter_revision": f"chapter-{number}-v1",
        "synced_at": object(),
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_chat_ready_accepts_three_chapters_and_consecutive_free_chat_slots():
    four_slots = [_chapter(4), _chapter(3), _chapter(1), _chapter(2)]
    five_slots = [
        _chapter(1),
        _chapter(2),
        _chapter(3),
        _chapter(4),
        _chapter(5),
    ]

    assert availability.is_chat_ready(four_slots) is True
    assert availability.is_chat_ready(five_slots) is True


@pytest.mark.parametrize(
    "chapters",
    [
        [_chapter(1), _chapter(2)],
        [_chapter(1), _chapter(2), _chapter(3)],
        [_chapter(1), _chapter(2), _chapter(2)],
        [_chapter(1), _chapter(2), _chapter(3), _chapter(5)],
    ],
)
def test_chat_ready_rejects_missing_duplicate_or_nonconsecutive_slots(chapters):
    assert availability.is_chat_ready(chapters) is False


@pytest.mark.parametrize(
    ("number", "field"),
    [
        (3, "turn_limit"),
        (4, "title"),
        (4, "goal"),
        (4, "chat_chapter_revision"),
        (4, "synced_at"),
    ],
)
def test_chat_ready_requires_mode_specific_and_synced_content_fields(number, field):
    chapters = [_chapter(1), _chapter(2), _chapter(3), _chapter(4)]
    chapters[number - 1] = _chapter(number, **{field: None})

    assert availability.is_chat_ready(chapters) is False


@pytest.mark.parametrize(
    ("number", "field", "value"),
    [
        (1, "title", ""),
        (4, "title", " \t"),
        (2, "goal", ""),
        (4, "goal", " \n"),
        (3, "chat_chapter_revision", ""),
        (4, "chat_chapter_revision", "   "),
    ],
)
def test_chat_ready_rejects_blank_synced_content(number, field, value):
    chapters = [_chapter(1), _chapter(2), _chapter(3), _chapter(4)]
    chapters[number - 1] = _chapter(number, **{field: value})

    assert availability.is_chat_ready(chapters) is False


@pytest.mark.parametrize("turn_limit", [0, -1])
def test_chat_ready_rejects_nonpositive_chapter_turn_limits(turn_limit):
    chapters = [_chapter(1), _chapter(2), _chapter(3), _chapter(4)]
    chapters[0] = _chapter(1, turn_limit=turn_limit)

    assert availability.is_chat_ready(chapters) is False


@pytest.mark.parametrize(
    "invalid",
    [
        _chapter(1, mode="FREE_CHAT"),
        _chapter(2, entry_stage="STRANGER"),
        _chapter(4, mode="CHAPTER"),
        _chapter(4, entry_stage="FLIRTING"),
        _chapter(4, turn_limit=15),
    ],
)
def test_chat_ready_rejects_mode_stage_and_turn_limit_mismatches(invalid):
    chapters = [_chapter(1), _chapter(2), _chapter(3), _chapter(4)]
    chapters[invalid.number - 1] = invalid

    assert availability.is_chat_ready(chapters) is False


def test_chat_ready_ignores_missing_duplicate_and_changed_slug_aliases():
    missing = [_chapter(1), _chapter(2), _chapter(3), _chapter(4)]
    duplicate = [
        _chapter(1, chapter_slug="same"),
        _chapter(2, chapter_slug="same"),
        _chapter(3, chapter_slug="same"),
        _chapter(4, chapter_slug="same"),
    ]
    changed = [
        _chapter(1, chapter_slug="new-1"),
        _chapter(2, chapter_slug=""),
        _chapter(3, chapter_slug="x" * 1000),
        _chapter(4, chapter_slug=None),
    ]

    assert availability.is_chat_ready(missing) is True
    assert availability.is_chat_ready(duplicate) is True
    assert availability.is_chat_ready(changed) is True
