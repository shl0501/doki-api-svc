from __future__ import annotations

from copy import deepcopy

import pytest

from app.services.character.chapter_sync import ChapterSyncError, parse_chapters


CHARACTER_UID = "11111111-1111-4111-8111-111111111111"
CHAPTER_UIDS = (
    "21111111-1111-4111-8111-111111111111",
    "31111111-1111-4111-8111-111111111111",
    "41111111-1111-4111-8111-111111111111",
    "51111111-1111-4111-8111-111111111111",
)


def _catalog(*, free_chat: bool = False) -> dict:
    chapters = [
        {
            "number": number,
            "chapterUid": CHAPTER_UIDS[number - 1],
            "chapterSlug": f"chapter-{number}",
            "chapterRevision": f"chapter-{number}-v1",
            "title": f"챕터 {number}",
            "goal": f"목표 {number}",
            "turnLimit": 15,
            "entryStage": stage,
            "mode": "CHAPTER",
            "backgrounds": [],
        }
        for number, stage in enumerate(
            ("STRANGER", "ACQUAINTANCE", "FLIRTING"), start=1
        )
    ]
    if free_chat:
        chapters.append(
            {
                "number": 4,
                "chapterUid": CHAPTER_UIDS[3],
                "chapterSlug": "video-call",
                "chapterRevision": "video-call-v1",
                "title": "영상통화",
                "goal": "자유롭게 통화한다",
                "turnLimit": None,
                "entryStage": "DATING",
                "mode": "FREE_CHAT",
                "backgrounds": ["CAFE"],
            }
        )
    return {"characterUid": CHARACTER_UID, "chapters": chapters}


def test_parse_chapters_accepts_three_main_and_trailing_free_chat() -> None:
    parsed = parse_chapters(_catalog(free_chat=True))

    assert [chapter.number for chapter in parsed.main_chapters] == [1, 2, 3]
    assert [chapter.number for chapter in parsed.free_chat_chapters] == [4]


@pytest.mark.parametrize(
    ("field", "value"),
    (("mode", "CHAPTER"), ("entryStage", "FLIRTING"), ("turnLimit", 12)),
)
def test_parse_chapters_rejects_invalid_trailing_free_chat(
    field: str, value: object
) -> None:
    payload = _catalog(free_chat=True)
    payload["chapters"][3][field] = value

    with pytest.raises(ChapterSyncError, match="FREE_CHAT"):
        parse_chapters(payload)


def test_parse_chapters_rejects_duplicate_uid_across_main_and_free_chat() -> None:
    payload = deepcopy(_catalog(free_chat=True))
    payload["chapters"][3]["chapterUid"] = payload["chapters"][0]["chapterUid"]

    with pytest.raises(ChapterSyncError) as raised:
        parse_chapters(payload)

    assert raised.value.code == "uid_mismatch"


def test_parse_chapters_keeps_three_chapter_catalog_compatible() -> None:
    parsed = parse_chapters(_catalog())

    assert [chapter.number for chapter in parsed.main_chapters] == [1, 2, 3]
    assert parsed.free_chat_chapters == []
