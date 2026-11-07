from unittest.mock import AsyncMock

import pytest

from app.services.character import chat_svc_control as control
from app.services.character.chat_svc_lifecycle import LifecycleTransportError
from tests.chat_clients import make_chat


def snapshot():
    return {"runId": "run", "ownerId": "1", "characterUid": "character", "chapterUid": "chapter",
            "stateVersion": 3, "admissionClosed": False, "status": "ACTIVE", "turnLimit": None,
            "usedTurns": 999, "assessedThroughTurn": 900, "cutoffTurn": None,
            "contentRef": {"releaseId": "release", "characterVersionId": 17,
                           "chapterVersionId": 23, "generationProfileVersionId": 31}}


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", [None, "ownerId", "runId", "characterUid", "chapterUid", "messages", "usedTurns"])
async def test_control_read_is_bounded_and_identity_checked(monkeypatch, invalid):
    chat = make_chat()
    body = snapshot()
    if invalid:
        body[invalid] = True if invalid == "usedTurns" else "wrong"
    request = AsyncMock(return_value=body)
    monkeypatch.setattr(control, "_request", request)
    if invalid:
        with pytest.raises(LifecycleTransportError):
            await control.read_control(chat, 1, "run", character_uid="character", chapter_uid="chapter")
    else:
        result = await control.read_control(chat, 1, "run", character_uid="character", chapter_uid="chapter")
        assert result.admits_generation
    request.assert_awaited_once_with(chat, "/internal/v2/runs/run/control", member_id=1, method="GET", max_bytes=16 * 1024)


@pytest.mark.parametrize("changes", [{"admissionClosed": True}, {"status": "RESOLVING"}, {"turnLimit": 999}])
def test_control_cannot_admit_closed_or_exhausted(changes):
    assert not control.RunControl.model_validate(snapshot() | changes).admits_generation


@pytest.mark.parametrize("field", ["characterVersionId", "chapterVersionId", "generationProfileVersionId"])
@pytest.mark.parametrize("invalid", [True, 0, -1, "17", 1.5, 2**63])
def test_content_version_ids_are_strict_positive_database_ids(field, invalid):
    body = snapshot()
    body["contentRef"][field] = invalid
    with pytest.raises(ValueError):
        control.RunControl.model_validate(body)
