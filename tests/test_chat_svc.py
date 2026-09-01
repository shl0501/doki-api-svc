import logging
from uuid import UUID

import pytest

from app.services.character import chat_svc


async def _noop_settle(member_id, character_id):
    return None


@pytest.mark.asyncio
async def test_ensure_run_takes_character_uid_as_third_positional(monkeypatch):
    """세 번째 위치 인자는 chat-svc 경계의 canonical character UID다."""
    seen: dict[str, object] = {}
    character_uid = UUID("abcdefab-cdef-4abc-8def-abcdefabcdef")

    async def fake_open_run(member_id, character_id, received_uid, *, prefix):
        seen["character_uid"] = received_uid
        return "run-1"

    monkeypatch.setattr(chat_svc, "_settle_pending", _noop_settle)
    monkeypatch.setattr(chat_svc, "_open_run", fake_open_run)

    assert await chat_svc.ensure_run(1, 2, character_uid) == "run-1"
    assert seen["character_uid"] == character_uid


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


@pytest.mark.asyncio
async def test_display_name_falls_back_to_none_when_nickname_is_blank(monkeypatch):
    """닉네임이 비어 있으면 이름을 안 보낸다.

    빈 문자열을 보내면 chat-svc 가 그것을 이름으로 받아 캐릭터가 아무도 아닌 사람을
    부르게 된다. 없으면 없다고 말해야 저쪽이 자기 기본 이름으로 떨어진다 — 가입 직후
    프로필을 아직 안 받은 회원이 여기 걸린다.
    """
    for blank in (None, "", "   "):
        class _Result:
            @staticmethod
            def one_or_none():
                return blank, "active"

        class _Session:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            @staticmethod
            async def execute(*args, **kwargs):
                return _Result()

        monkeypatch.setattr(
            "app.db.session.AsyncSessionLocal", lambda: _Session(), raising=False
        )
        assert await chat_svc._display_name_for(1) is None
