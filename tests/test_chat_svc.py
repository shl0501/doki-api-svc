import logging
from uuid import UUID

import pytest

from app.services.character import chat_svc


async def _noop_settle(member_id, character_id):
    return None


@pytest.mark.asyncio
async def test_ensure_run_takes_slug_as_third_positional(monkeypatch):
    """세 번째 위치 인자는 슬러그다.

    여기 `stage` 가 끼어 있던 동안 오프닝 경로가 슬러그를 그 자리에 넘겼고,
    `slug` 는 None 으로 남아 run 을 못 열었다 — 첫 인사가 매번 502 였다.
    시그니처가 조용히 삼키는 자리라 타입도 로그도 잡아 주지 못했다.
    """
    seen: dict[str, object] = {}

    async def fake_open_run(member_id, character_id, slug, *, prefix):
        seen["slug"] = slug
        return "run-1"

    monkeypatch.setattr(chat_svc, "_settle_pending", _noop_settle)
    monkeypatch.setattr(chat_svc, "_open_run", fake_open_run)

    assert await chat_svc.ensure_run(1, 2, "seo-jian") == "run-1"
    assert seen["slug"] == "seo-jian"


@pytest.mark.asyncio
async def test_finalize_run_parses_canonical_unlocked_chapter_uid(monkeypatch):
    async def finalized(member_id, run_id):
        return {
            "settlement": {"outcome": "PASS", "reasonCodes": ["GOAL_MET"]},
            "relationship": {"axes": {"trust": 7}},
            "unlockedChapterUid": "abcdefab-cdef-4abc-8def-abcdefabcdef",
            "unlockedChapterId": "legacy-must-not-be-used",
        }

    monkeypatch.setattr(chat_svc, "_finalize_raw", finalized)

    result = await chat_svc.finalize_run(1, "run-1")

    assert result is not None
    assert result.passed is True
    assert result.next_chapter_uid == UUID("abcdefab-cdef-4abc-8def-abcdefabcdef")
    assert not hasattr(result, "next_chapter_id")


@pytest.mark.asyncio
async def test_finalize_run_keeps_absent_unlocked_chapter_uid_as_none(monkeypatch):
    async def finalized(member_id, run_id):
        return {
            "settlement": {"outcome": "PASS"},
            "unlockedChapterId": "legacy-must-not-be-used",
        }

    monkeypatch.setattr(chat_svc, "_finalize_raw", finalized)

    result = await chat_svc.finalize_run(1, "run-1")

    assert result is not None
    assert result.next_chapter_uid is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcome", "expected_passed"), [("PASS", True), ("FAIL", False)]
)
async def test_finalize_run_accepts_explicit_null_unlocked_chapter_uid(
    monkeypatch, outcome, expected_passed
):
    async def finalized(member_id, run_id):
        return {
            "settlement": {"outcome": outcome},
            "unlockedChapterUid": None,
        }

    monkeypatch.setattr(chat_svc, "_finalize_raw", finalized)

    result = await chat_svc.finalize_run(1, "run-1")

    assert result is not None
    assert result.passed is expected_passed
    assert result.next_chapter_uid is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_uid",
    [
        "ABCDEFAB-CDEF-4ABC-8DEF-ABCDEFABCDEF",
        "abcdefabcdef4abc8defabcdefabcdef",
        "{abcdefab-cdef-4abc-8def-abcdefabcdef}",
        "urn:uuid:abcdefab-cdef-4abc-8def-abcdefabcdef",
        "not-a-uuid",
        123,
        {"uid": "abcdefab-cdef-4abc-8def-abcdefabcdef"},
        ["abcdefab-cdef-4abc-8def-abcdefabcdef"],
    ],
    ids=[
        "uppercase",
        "compact",
        "braces",
        "urn",
        "malformed",
        "integer",
        "object",
        "array",
    ],
)
async def test_finalize_run_rejects_noncanonical_unlocked_chapter_uid_safely(
    monkeypatch, caplog, invalid_uid
):
    async def finalized(member_id, run_id):
        return {
            "settlement": {"outcome": "PASS"},
            "unlockedChapterUid": invalid_uid,
            "privateNote": "sensitive-response-marker",
        }

    monkeypatch.setattr(chat_svc, "_finalize_raw", finalized)

    with caplog.at_level(logging.WARNING, logger=chat_svc.logger.name):
        try:
            result = await chat_svc.finalize_run(1, "run-1")
        except Exception as error:  # noqa: BLE001 - contract forbids propagation
            pytest.fail(f"finalize_run leaked {type(error).__name__}")

    assert result is None
    assert "chat_svc.finalize_invalid_unlocked_chapter_uid run=run-1" in caplog.text
    assert "sensitive-response-marker" not in caplog.text
