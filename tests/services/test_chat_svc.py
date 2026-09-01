"""chat_svc 챕터 선택 — journey 상태만 보고 고른다. 이름 규칙 조립은 없다."""
from app.services.character.chat_svc import pick_chapter

CHAPTER_UID_A = "11111111-1111-4111-8111-111111111111"
CHAPTER_UID_B = "21111111-1111-4111-8111-111111111111"
CHAPTER_UID_C = "31111111-1111-4111-8111-111111111111"
CHAPTER_UID_X = "41111111-1111-4111-8111-111111111111"


def test_pick_chapter_prefers_first_openable():
    chapters = [
        {"chapterUid": CHAPTER_UID_A, "status": "PASSED"},
        {"chapterUid": CHAPTER_UID_B, "status": "FAILED"},
        {"chapterUid": CHAPTER_UID_C, "status": "AVAILABLE"},
    ]
    # FAILED 는 재도전 가능이므로 순서상 먼저 온 B 를 고른다.
    assert pick_chapter(chapters) == CHAPTER_UID_B


def test_pick_chapter_in_progress_is_openable():
    chapters = [{"chapterUid": CHAPTER_UID_X, "status": "IN_PROGRESS"}]
    assert pick_chapter(chapters) == CHAPTER_UID_X


def test_pick_chapter_none_when_nothing_openable():
    chapters = [
        {"chapterUid": CHAPTER_UID_A, "status": "PASSED"},
        {"chapterUid": CHAPTER_UID_B, "status": "LOCKED"},
    ]
    assert pick_chapter(chapters) is None


def test_pick_chapter_empty():
    assert pick_chapter([]) is None
