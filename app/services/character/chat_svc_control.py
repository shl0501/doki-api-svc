"""Bounded scalar admission recovery; never a dialogue or settlement read."""

from app.services.character.chat_svc_http import ChatSvcClients
from typing import Annotated, Literal
from urllib.parse import quote

from pydantic import Field, model_validator

from app.services.character import chat_svc_limits as limits
from app.services.character.chat_svc_lifecycle import (
    LifecycleTransportError, StrictBody, Token, _request,
)

Count = Annotated[int, Field(strict=True, ge=0, le=2**63 - 1)]


VersionId = Annotated[int, Field(strict=True, ge=1, le=2**63 - 1)]


class ContentRef(StrictBody):
    releaseId: Token
    characterVersionId: VersionId
    chapterVersionId: VersionId
    generationProfileVersionId: VersionId


class RunControl(StrictBody):
    runId: Token
    ownerId: Token
    characterUid: Token
    chapterUid: Token
    stateVersion: Count
    admissionClosed: Annotated[bool, Field(strict=True)]
    status: Literal["ACTIVE", "RESOLVING", "COMPLETED", "ABANDONED"]
    turnLimit: Count | None
    usedTurns: Count
    assessedThroughTurn: Count
    cutoffTurn: Count | None
    contentRef: ContentRef

    @model_validator(mode="after")
    def coherent(self):
        if self.assessedThroughTurn > self.usedTurns or (
            self.cutoffTurn is not None and self.cutoffTurn > self.usedTurns
        ):
            raise ValueError("inconsistent control cursors")
        return self

    @property
    def remainingTurns(self):
        return None if self.turnLimit is None else max(0, self.turnLimit - self.usedTurns)

    @property
    def admits_generation(self):
        return self.status == "ACTIVE" and not self.admissionClosed and (
            self.turnLimit is None or self.usedTurns < self.turnLimit
        )


async def read_control(chat: ChatSvcClients, member_id, run_id, *, character_uid, chapter_uid):
    body = await _request(
        chat,
        f"/internal/v2/runs/{quote(run_id, safe='')}/control",
        member_id=member_id, method="GET", max_bytes=limits.MAX_ITEM_BYTES,
    )
    try:
        result = RunControl.model_validate(body)
    except ValueError as exc:
        raise LifecycleTransportError("invalid run control") from exc
    if (result.runId, result.ownerId, result.characterUid, result.chapterUid) != (
        run_id, str(member_id), str(character_uid), str(chapter_uid)
    ):
        raise LifecycleTransportError("run control identity mismatch")
    return result
