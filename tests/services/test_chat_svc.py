"""chat_svc 챕터 선택 — journey 상태만 보고 고른다. 이름 규칙 조립은 없다."""
from app.services.character.chat_svc import pick_chapter


def test_pick_chapter_prefers_first_openable():
    chapters = [
        {"chapterId": "A", "status": "PASSED"},
        {"chapterId": "B", "status": "FAILED"},
        {"chapterId": "C", "status": "AVAILABLE"},
    ]
    # FAILED 는 재도전 가능이므로 순서상 먼저 온 B 를 고른다.
    assert pick_chapter(chapters) == "B"


def test_pick_chapter_in_progress_is_openable():
    assert pick_chapter([{"chapterId": "X", "status": "IN_PROGRESS"}]) == "X"


def test_pick_chapter_none_when_nothing_openable():
    chapters = [
        {"chapterId": "A", "status": "PASSED"},
        {"chapterId": "B", "status": "LOCKED"},
    ]
    assert pick_chapter(chapters) is None


def test_pick_chapter_empty():
    assert pick_chapter([]) is None
